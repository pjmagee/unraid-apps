# thermopro-ble

ThermoPro TP357 / TP358 / TP359 temperature + humidity sensors, served as JSON and
Prometheus metrics. **No BlueZ, no D-Bus, no `bleak`, no Python dependencies at all.**

```bash
docker run -d --name thermopro-ble --restart unless-stopped \
  --net=host --cap-add=NET_ADMIN --cap-add=NET_RAW \
  -e HCI_USB_ID=2357:0604 \
  -e TP_LABELS='C4:7E:0D:A6:8C:F9=Office,C5:E6:E7:DD:A5:AE=Lounge' \
  ghcr.io/pjmagee/thermopro-ble:latest
```

```
GET :8102/sensors    latest reading per sensor
GET :8102/discover   every BLE device heard — use this to find your sensor MACs
GET :8102/metrics    Prometheus
GET :8102/healthz    scanning true/false, adapter errors
```

`--net=host` is **required**, not a convenience: `AF_BLUETOOTH` sockets are scoped to
the network namespace, so `hci*` devices do not exist inside a bridge network. No
published port or added capability substitutes. `NET_ADMIN` + `NET_RAW` are the complete
privilege requirement — it does **not** need `--privileged` and does **not** need
`/var/run/dbus` mounted, because it never talks to `bluetoothd`.

## Why not bleak + the thermopro-ble library

Because some hosts have no BlueZ userspace. Unraid has no `bluetoothd`, no
`bluetoothctl`, no `hciconfig`, and `bleak`'s Linux backend is a D-Bus client of
`bluetoothd`. The usual workaround is to run a second `dbus-daemon` and a `bluetoothd`
inside the container — for a service whose entire job is listening to broadcasts.

Instead this drives the controller over a raw HCI socket in ~120 lines of stdlib.
Decoding follows [Bluetooth-Devices/thermopro-ble](https://github.com/Bluetooth-Devices/thermopro-ble)
(`parser.py`, TP3x branch), reimplemented rather than imported: importing it pulls in
`habluetooth` + `bleak` and requires synthesising `BluetoothServiceInfoBleak` objects —
the whole dependency tree being avoided.

`test_decode.py` pins the byte layout against upstream so the reimplementation cannot
drift silently. It runs in CI on every push, before anything is published:

```bash
docker run --rm ghcr.io/pjmagee/thermopro-ble:latest python test_decode.py
```

## Five things that each cost an hour

1. **`HCI_CHANNEL_RAW` cannot scan.** The kernel brings the USB transport up and loads
   controller firmware, but nothing enables LE host support — that is `bluetoothd`'s job
   via the mgmt interface. Every LE command returns `0x0C Command Disallowed`.
   `HCI_CHANNEL_USER` hands you the bare controller, and this issues `HCI Reset` →
   `Write LE Host Supported` → `LE Set Event Mask` itself.

2. **The `HCI_FILTER` sockopt must be 16 bytes, not 14.** `struct hci_ufilter` is 14
   bytes of fields padded to 16, and since kernel 6.9 `copy_safe_from_sockptr()` rejects
   `optlen < sizeof(struct)`. Every pre-6.9 example online sends 14 and gets `EINVAL`.

3. **`bind()` has to go through `ctypes`.** CPython in the slim images is not built
   against `bluetooth/bluetooth.h`, so `socket.bind()` cannot format a `sockaddr_hci`
   and raises `"wrong format"`.

4. **Name and readings arrive in separate advertisements.** `ADV_IND` carries the
   manufacturer data with no name; the `SCAN_RSP` that follows carries the name with no
   manufacturer data. Decode off a per-MAC merged record or you get zero sensors while
   very clearly receiving data. This needs `SCAN_TYPE=1` (active) to solicit the scan
   response at all — under passive scanning you may never learn the name, which is what
   `TP_FORCE_MACS` is for.

5. **`hciN` is not a stable identifier — never pin to it.** A `command 0x0c03 tx timeout`
   makes the kernel reset the USB device, and it comes back as the **next** index
   (`hci1` → `hci2`) with the USB device unchanged on the bus. The numbering only ever
   climbs, so a container pinned to `HCI_DEV=1` fails `ENODEV` forever and cannot
   self-heal. Hence `HCI_USB_ID`, resolved through sysfs on **every scan attempt** rather
   than once at startup, so a renumber recovers on the next retry.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `HCI_USB_ID` | *(unset)* | `vendor:product`, e.g. `2357:0604`. **Prefer this over `HCI_DEV`** — see gotcha 5. Unset falls back to `HCI_DEV`. |
| `HCI_DEV` | `0` | `hciN` index. Only used when `HCI_USB_ID` is unset. |
| `PORT` | `8102` | Real host port — host networking, so not a mapping |
| `TP_LABELS` | *(none)* | `AA:BB:CC:DD:EE:FF=Office,…`. Get MACs from `/discover` |
| `SCAN_TYPE` | `1` | `1` = active. See gotcha 4 |
| `STALE_AFTER` | `900` | Readings older than this are flagged `stale: true`. Still served |
| `TP_FORCE_MACS` | *(none)* | Decode a MAC as TP3x even with no name captured |

Whichever adapter is selected is **seized exclusively** — nothing else on the host can
use it while this runs. That is inherent to a user channel, and the reason to give it a
dedicated dongle rather than your only adapter.

## Reception, before you blame the software

Check `/discover` and the `rssi_dbm` field first. Rule of thumb: same room −40..−60,
through a wall −60..−80, marginal below −90.

A real example worth knowing about: an onboard Intel controller on an M.2 Wi-Fi card
heard exactly **one** BLE device in 60 s at **−98 dBm**, while its Wi-Fi side saw three
APs at −89 dBm — both radios 30–40 dB down, because the card's antennas were not
connected. A sensor sitting *on top of the case* was still only −100 dBm and delivered
4 advertisements in 45 s. Adding a **TP-Link UB500** in a rear USB port took that same
sensor to **−52 dBm**, and the host from 1 device to 62 devices / 3453 reports in 20 s.

## Dongle compatibility

**Realtek RTL8761B** dongles are plug-and-play on most current kernels — the TP-Link
UB500 / UB500 Plus (`2357:0604`) is mainlined in `btusb` since 5.16, and distributions
generally ship `rtl8761b_fw.bin` / `rtl8761bu_fw.bin`.

**Broadcom dongles need `brcm/BCM207xx` firmware that many NAS distributions do not
ship at all**, no matter what the product listing claims about Linux support. The
Plugable BTD400 is the trap: it is the one that advertises "Linux, Raspberry Pi", and it
is Broadcom.

"Bluetooth 6.0" dongles are a worse bet than older ones — their chipsets tend to be
newer than the firmware in your kernel tree.

## Limitations

- **Only the TP3x layout is decoded.** TP96/TP97 probe thermometers use different
  structs (`<BHHH`, `<BHHfffHHH`); they are recognised but not parsed.
- **The adapter is held exclusively.** By design — it is the only way to scan without
  BlueZ — but it means one adapter per consumer.
- **Sensors are broadcast-only.** No pairing, no history: you get whatever the sensor
  last shouted. A missing sensor means a missing signal, not a fault.
