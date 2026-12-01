#!/usr/bin/env python3
"""ThermoPro BLE sensors -> HTTP JSON + Prometheus.

Reads TP357/TP358/TP359 temperature+humidity sensors by listening to their BLE
advertisements, and serves the latest reading per device.

WHY THIS TALKS TO THE CONTROLLER DIRECTLY
-----------------------------------------
The obvious implementation is `bleak` + the upstream `thermopro-ble` library.
It cannot work on Unraid: there is no BlueZ userspace on this host at all — no
bluetoothd, no bluetoothctl, no hciconfig — and bleak's Linux backend is a
D-Bus client of bluetoothd. Installing BlueZ into the container is possible but
means running a second dbus-daemon plus bluetoothd against the host's adapter.

So we drive HCI ourselves. Three things cost a session to find; keep them:

1. HCI_CHANNEL_RAW is a dead end. The kernel brings the USB transport up and
   loads controller firmware, but nothing ever enables LE host support because
   that is bluetoothd's job via the mgmt interface. Every LE command on a raw
   channel comes back 0x0C "Command Disallowed". HCI_CHANNEL_USER instead takes
   exclusive ownership of the controller and lets us run the LE init ourselves.

2. The HCI_FILTER sockopt must be 16 bytes, not 14. struct hci_ufilter is 14
   bytes of fields but pads to 16, and since kernel 6.9 copy_safe_from_sockptr()
   rejects optlen < sizeof(struct). Every pre-6.9 example on the internet sends
   14 and gets EINVAL on this kernel. (We no longer set a filter at all on the
   user channel, but the same rule bites anyone re-adding one.)

3. bind() goes through ctypes. CPython in the slim images is not built against
   bluetooth/bluetooth.h, so socket.bind() cannot format a sockaddr_hci and
   raises "wrong format". Calling libc directly makes this independent of how
   the base image was compiled.

CONSEQUENCE: HCI_CHANNEL_USER is exclusive. While this container runs, nothing
else on the host can use that adapter. Point HCI_DEV at a dedicated dongle and
leave the onboard controller free.

Decoding follows Bluetooth-Devices/thermopro-ble (parser.py, TP3x branch). Note
`data` there is the manufacturer-data payload with the 2-byte company ID
RE-PREPENDED, and the temperature is read from data[1:3] — i.e. it overlaps the
company ID field, because ThermoPro packs real payload into it. The raw AD type
0xFF payload we get off the wire therefore maps to upstream's `data` one-for-one
with no adjustment. Do not "fix" the offsets to skip the company ID.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import fcntl
import glob
import json
import os
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- config

HCI_DEV = int(os.environ.get("HCI_DEV", "0"))
# Prefer selecting the adapter by USB "vendor:product" over the hciN index.
# hciN is NOT stable: on 2026-08-12 the UB500 hit an HCI Reset tx timeout, the
# kernel reset the USB device, and it came back as hci2 while HCI_DEV=1 pointed
# at a device that no longer existed. The index only ever counts upward, so a
# pinned index never recovers on its own.
HCI_USB_ID = os.environ.get("HCI_USB_ID", "").strip().lower()
PORT = int(os.environ.get("PORT", "8102"))
# Active scan (1) solicits SCAN_RSP, which is where these sensors put their
# name. Passive (0) is quieter but you may only ever see the manufacturer data,
# and without a name we cannot tell a ThermoPro from anything else - use
# TP_FORCE_MACS in that case.
SCAN_TYPE = int(os.environ.get("SCAN_TYPE", "1"))
STALE_AFTER = float(os.environ.get("STALE_AFTER", "900"))
NAME_PREFIXES = tuple(
    p.strip() for p in os.environ.get("NAME_PREFIXES", "TP35,TP39,TP96,TP97").split(",") if p.strip()
)
# "AA:BB:CC:DD:EE:FF=Office,11:22:...=Bedroom"
LABELS = {}
for pair in os.environ.get("TP_LABELS", "").split(","):
    if "=" in pair:
        mac, _, label = pair.partition("=")
        LABELS[mac.strip().upper()] = label.strip()
# Decode these MACs as TP3x even if we never catch an advertised name.
FORCE_MACS = {m.strip().upper() for m in os.environ.get("TP_FORCE_MACS", "").split(",") if m.strip()}
# Keep /discover bounded: forget anything unseen for this long.
DISCOVER_TTL = float(os.environ.get("DISCOVER_TTL", "3600"))

# ---------------------------------------------------------------- HCI

AF_BLUETOOTH = 31
BTPROTO_HCI = 1
HCI_CHANNEL_USER = 1
HCIDEVDOWN = 0x400448CA

# Upstream BATTERY_VALUE_TO_LEVEL. Value 3 is deliberately absent: the sensor
# reports it but upstream emits no battery reading for it, so neither do we.
BATTERY_VALUE_TO_LEVEL = {0: 1, 1: 50, 2: 100}

_libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _bind_hci(fd: int, dev: int, channel: int) -> None:
    sa = struct.pack("<HHH", AF_BLUETOOTH, dev, channel)
    buf = ctypes.create_string_buffer(sa, len(sa))
    if _libc.bind(fd, buf, len(sa)) != 0:
        err = ctypes.get_errno()
        raise OSError(err, f"bind hci{dev} channel {channel}: {os.strerror(err)}")


def resolve_hci_dev() -> int:
    """Return the hciN index to use, re-resolved on every scan attempt.

    With HCI_USB_ID set we walk sysfs to find the adapter belonging to that USB
    device, so a renumber (hci1 -> hci2 after a USB reset) self-heals instead of
    stranding us on a dead index. Falls back to the fixed HCI_DEV.
    """
    if not HCI_USB_ID:
        return HCI_DEV
    for path in sorted(glob.glob("/sys/class/bluetooth/hci*")):
        node = os.path.realpath(path)
        # Walk up from .../usb3/3-9/3-9:1.0/bluetooth/hciN to the USB device
        # directory, which is the first ancestor carrying idVendor.
        probe = node
        for _ in range(6):
            probe = os.path.dirname(probe)
            vendor_file = os.path.join(probe, "idVendor")
            if os.path.exists(vendor_file):
                try:
                    with open(vendor_file) as fh:
                        vendor = fh.read().strip()
                    with open(os.path.join(probe, "idProduct")) as fh:
                        product = fh.read().strip()
                except OSError:
                    break
                if f"{vendor}:{product}".lower() == HCI_USB_ID:
                    return int(os.path.basename(node)[3:])
                break
    raise RuntimeError(
        f"no Bluetooth adapter matching USB {HCI_USB_ID} "
        f"(present: {[os.path.basename(p) for p in sorted(glob.glob('/sys/class/bluetooth/hci*'))] or 'none'})"
    )


def _dev_down(dev: int) -> None:
    """User channel requires the device down; the kernel stack must let go first."""
    ctl = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI)
    try:
        fcntl.ioctl(ctl.fileno(), HCIDEVDOWN, dev)
    except OSError as exc:
        log(f"HCIDEVDOWN hci{dev}: {exc} (usually fine - already down)")
    finally:
        ctl.close()


class Controller:
    """A bare BLE controller on an exclusive user channel."""

    def __init__(self, dev: int):
        _dev_down(dev)
        self.sock = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI)
        try:
            _bind_hci(self.sock.fileno(), dev, HCI_CHANNEL_USER)
        except OSError:
            self.sock.close()
            raise
        self.sock.settimeout(1.0)

    def cmd(self, ogf: int, ocf: int, params: bytes = b"", label: str = "", wait: float = 3.0) -> int:
        opcode = (ogf << 10) | ocf
        self.sock.send(struct.pack("<BHB", 0x01, opcode, len(params)) + params)
        deadline = time.time() + wait
        while time.time() < deadline:
            try:
                buf = self.sock.recv(4096)
            except socket.timeout:
                continue
            # 0x0E Command Complete
            if len(buf) >= 7 and buf[0] == 0x04 and buf[1] == 0x0E:
                if struct.unpack("<H", buf[4:6])[0] == opcode:
                    status = buf[6]
                    if status != 0:
                        log(f"  {label}: FAILED status=0x{status:02X}")
                    return status
        log(f"  {label}: timed out")
        return -1

    def init_le(self) -> bool:
        """Bring a freshly-seized controller up for LE scanning."""
        steps = (
            (0x03, 0x0003, b"", "HCI Reset"),
            # bit 4 Disconnection Complete, 14 Cmd Complete, 15 Cmd Status, 61 LE Meta
            (0x03, 0x0001, struct.pack("<Q", 0x2000_8000_0000_C010), "Set Event Mask"),
            (0x03, 0x006D, struct.pack("<BB", 0x01, 0x00), "Write LE Host Supported"),
            # bit 1 Advertising Report, bit 10 Extended Advertising Report
            (0x08, 0x0001, struct.pack("<Q", 0x0000_0000_0000_0402), "LE Set Event Mask"),
        )
        for ogf, ocf, params, label in steps:
            if self.cmd(ogf, ocf, params, label) != 0:
                return False
        return True

    def start_scan(self) -> bool:
        # interval == window == 0x0060 (60 ms) is a 100% duty cycle: we are
        # always listening, which matters for sensors that beacon infrequently.
        self.cmd(0x08, 0x000C, struct.pack("<BB", 0x00, 0x00), "LE Scan Disable")
        if self.cmd(0x08, 0x000B, struct.pack("<BHHBB", SCAN_TYPE, 0x0060, 0x0060, 0x00, 0x00),
                    "LE Set Scan Parameters") != 0:
            return False
        return self.cmd(0x08, 0x000C, struct.pack("<BB", 0x01, 0x00), "LE Scan Enable") == 0

    def close(self) -> None:
        # Stop scanning, then reset the controller ourselves before handing it
        # back. Closing a user channel makes the kernel issue its own HCI Reset;
        # if the controller is still mid-scan that can time out ("command 0x0c03
        # tx timeout"), and the kernel then resets the USB device, which
        # renumbers the adapter. Settling it first makes that far less likely.
        for ogf, ocf, params, label in (
            (0x08, 0x000C, struct.pack("<BB", 0x00, 0x00), "LE Scan Disable"),
            (0x03, 0x0003, b"", "HCI Reset"),
        ):
            try:
                self.cmd(ogf, ocf, params, label, wait=1.0)
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass


def parse_ad(data: bytes) -> dict[int, list[bytes]]:
    """Split an advertising payload into {AD type: [payloads]}."""
    out: dict[int, list[bytes]] = {}
    i = 0
    while i < len(data):
        length = data[i]
        if length == 0 or i + 1 + length > len(data):
            break
        out.setdefault(data[i + 1], []).append(bytes(data[i + 2 : i + 1 + length]))
        i += 1 + length
    return out


def decode_thermopro(name: str, mfr: bytes) -> dict | None:
    """Mirror of thermopro-ble's TP3x branch. `mfr` is the raw AD 0xFF payload."""
    if len(mfr) < 6:
        return None
    out: dict[str, float] = {}
    battery = BATTERY_VALUE_TO_LEVEL.get(mfr[4] & 3)
    if battery is not None:
        out["battery_pct"] = battery
    # Upstream reads battery first and bails on an all-FF temperature, so a
    # sensor reporting no reading still reports its battery.
    if mfr[1:4] == b"\xff\xff\xff":
        return out or None
    temp, humidity = struct.unpack("<hB", mfr[1:4])
    out["temperature_c"] = round(temp / 10, 1)
    out["humidity_pct"] = humidity
    return out


# ---------------------------------------------------------------- state

class Store:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.devices: dict[str, dict] = {}      # every BLE device heard
        self.sensors: dict[str, dict] = {}      # decoded ThermoPro readings
        self.scanning = False
        self.adapter = f"hci{HCI_DEV}"
        self.adapter_error: str | None = None
        self.started = time.time()
        self.reports = 0

    def observe(self, mac: str, name: str, mfr: bytes, rssi: int) -> None:
        now = time.time()
        with self._lock:
            self.reports += 1
            dev = self.devices.setdefault(mac, {"mac": mac, "name": "", "rssi": 0, "first_seen": now})
            dev["last_seen"] = now
            dev["rssi"] = rssi
            if name:
                dev["name"] = name
            if mfr:
                dev["manufacturer_data"] = mfr.hex()

            # Name and manufacturer data usually arrive in different reports
            # (SCAN_RSP vs ADV_IND), so decode off the merged record.
            merged_name = dev.get("name", "")
            merged_mfr = bytes.fromhex(dev.get("manufacturer_data", "")) if dev.get("manufacturer_data") else b""
            is_tp = merged_name.startswith(NAME_PREFIXES) or mac in FORCE_MACS
            if not is_tp or not merged_mfr:
                return
            # Only the TP3x layout is implemented; TP96/TP97 use different structs.
            if not (merged_name.startswith("TP3") or mac in FORCE_MACS):
                return
            values = decode_thermopro(merged_name, merged_mfr)
            if values is None:
                return
            reading = {
                "mac": mac,
                "name": merged_name,
                "model": merged_name.split(" ")[0] if merged_name else "unknown",
                "label": LABELS.get(mac, merged_name.split(" ")[0] if merged_name else mac),
                "rssi_dbm": rssi,
                "last_seen": now,
                **values,
            }
            previous = self.sensors.get(mac)
            self.sensors[mac] = reading
            if previous is None:
                log(f"sensor found: {mac} {merged_name!r} -> {values}")

    def prune(self) -> None:
        cutoff = time.time() - DISCOVER_TTL
        with self._lock:
            for mac in [m for m, d in self.devices.items() if d.get("last_seen", 0) < cutoff]:
                del self.devices[mac]

    def snapshot_sensors(self) -> list[dict]:
        now = time.time()
        with self._lock:
            out = []
            for reading in self.sensors.values():
                item = dict(reading)
                item["age_seconds"] = round(now - reading["last_seen"], 1)
                item["stale"] = item["age_seconds"] > STALE_AFTER
                item["last_seen"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(reading["last_seen"]))
                out.append(item)
        return sorted(out, key=lambda r: r["label"])

    def snapshot_devices(self) -> list[dict]:
        now = time.time()
        with self._lock:
            out = [
                {
                    "mac": d["mac"],
                    "name": d.get("name", ""),
                    "rssi_dbm": d.get("rssi", 0),
                    "manufacturer_data": d.get("manufacturer_data", ""),
                    "age_seconds": round(now - d.get("last_seen", now), 1),
                    "looks_thermopro": d.get("name", "").startswith(NAME_PREFIXES),
                }
                for d in self.devices.values()
            ]
        return sorted(out, key=lambda d: d["rssi_dbm"], reverse=True)


STORE = Store()


# ---------------------------------------------------------------- scanner

def scan_session() -> None:
    # Resolved per attempt, not once at import: the adapter can renumber under us.
    dev = resolve_hci_dev()
    ctrl = Controller(dev)
    try:
        if not ctrl.init_le():
            raise RuntimeError("LE init failed")
        if not ctrl.start_scan():
            raise RuntimeError("scan enable failed")
        STORE.scanning = True
        STORE.adapter = f"hci{dev}"
        STORE.adapter_error = None
        log(f"scanning on hci{dev} ({'active' if SCAN_TYPE else 'passive'})")

        last_prune = time.time()
        while True:
            # Prune on the clock, not on idle. This used to run only on a recv
            # timeout, but an active scan in a busy RF neighbourhood delivers
            # ~150 reports/s, so recv never idles for a full second and prune
            # never ran. Phones rotate random MACs every ~15 min, so `devices`
            # grew without bound: 549,628 entries / ~280 MB RSS after 20 days.
            if time.time() - last_prune > 300:
                STORE.prune()
                last_prune = time.time()
            try:
                buf = ctrl.sock.recv(4096)
            except socket.timeout:
                continue
            # 0x04 HCI event, 0x3E LE Meta, subevent 0x02 Advertising Report
            if len(buf) < 5 or buf[0] != 0x04 or buf[1] != 0x3E or buf[3] != 0x02:
                continue
            offset = 5
            for _ in range(buf[4]):
                if offset + 9 > len(buf):
                    break
                addr = buf[offset + 2 : offset + 8]
                dlen = buf[offset + 8]
                payload = buf[offset + 9 : offset + 9 + dlen]
                tail = offset + 9 + dlen
                rssi = struct.unpack("b", buf[tail : tail + 1])[0] if tail < len(buf) else 0
                offset = tail + 1
                mac = ":".join(f"{b:02X}" for b in reversed(addr))
                ad = parse_ad(payload)
                name = ""
                for ad_type in (0x09, 0x08):  # complete, then shortened local name
                    if ad_type in ad:
                        name = ad[ad_type][0].decode("utf-8", "replace")
                        break
                STORE.observe(mac, name, ad.get(0xFF, [b""])[0], rssi)
    finally:
        STORE.scanning = False
        ctrl.close()


def scanner_loop() -> None:
    backoff = 2.0
    while True:
        try:
            scan_session()
            backoff = 2.0
        except Exception as exc:  # adapter unplugged, busy, or gone
            STORE.scanning = False
            STORE.adapter_error = str(exc)
            log(f"scanner: {exc} - retrying in {backoff:.0f}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60.0)


# ---------------------------------------------------------------- http

def render_metrics() -> str:
    lines = [
        "# HELP thermopro_up 1 when the adapter is scanning.",
        "# TYPE thermopro_up gauge",
        f"thermopro_up {1 if STORE.scanning else 0}",
        "# HELP thermopro_advertising_reports_total BLE advertising reports processed.",
        "# TYPE thermopro_advertising_reports_total counter",
        f"thermopro_advertising_reports_total {STORE.reports}",
    ]
    specs = (
        ("thermopro_temperature_celsius", "temperature_c", "gauge", "Temperature in Celsius."),
        ("thermopro_humidity_percent", "humidity_pct", "gauge", "Relative humidity percent."),
        ("thermopro_battery_percent", "battery_pct", "gauge", "Battery level percent."),
        ("thermopro_rssi_dbm", "rssi_dbm", "gauge", "Signal strength of the last advertisement."),
        ("thermopro_last_seen_age_seconds", "age_seconds", "gauge", "Seconds since the last advertisement."),
    )
    readings = STORE.snapshot_sensors()
    for metric, key, kind, help_text in specs:
        lines.append(f"# HELP {metric} {help_text}")
        lines.append(f"# TYPE {metric} {kind}")
        for r in readings:
            if key not in r:
                continue
            labels = f'mac="{r["mac"]}",name="{r["name"]}",label="{r["label"]}"'
            lines.append(f"{metric}{{{labels}}} {r[key]}")
    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload) -> None:
        self._send(code, json.dumps(payload, indent=2).encode(), "application/json")

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0].rstrip("/") or "/"
        if path == "/sensors":
            readings = STORE.snapshot_sensors()
            self._json(200, {"count": len(readings), "sensors": readings})
        elif path == "/discover":
            devices = STORE.snapshot_devices()
            self._json(200, {"count": len(devices), "devices": devices})
        elif path == "/metrics":
            self._send(200, render_metrics().encode(), "text/plain; version=0.0.4")
        elif path in ("/", "/healthz"):
            healthy = STORE.scanning
            self._json(200 if healthy else 503, {
                "status": "ok" if healthy else "degraded",
                "scanning": STORE.scanning,
                "adapter": STORE.adapter,
                "adapter_selector": HCI_USB_ID or f"hci{HCI_DEV} (fixed index)",
                "adapter_error": STORE.adapter_error,
                "sensors": len(STORE.sensors),
                "devices_seen": len(STORE.devices),
                "reports": STORE.reports,
                "uptime_seconds": round(time.time() - STORE.started, 1),
            })
        else:
            self._json(404, {"error": "not found", "routes": ["/sensors", "/discover", "/metrics", "/healthz"]})

    def log_message(self, fmt: str, *args) -> None:
        pass  # the access log is noise; scanner events are what matter


def main() -> None:
    selector = f"usb {HCI_USB_ID}" if HCI_USB_ID else f"hci{HCI_DEV} (fixed index)"
    log(f"thermopro-ble starting: adapter={selector} port={PORT} labels={LABELS or 'none'}")
    threading.Thread(target=scanner_loop, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
