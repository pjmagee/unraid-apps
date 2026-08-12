#!/usr/bin/env python3
"""One-shot BLE reception check. Prints every device heard, loudest first.

  docker run --rm --net=host --cap-add=NET_ADMIN --cap-add=NET_RAW \
    -e HCI_DEV=1 thermopro-ble python probe.py 25

Use this to (a) sanity-check the antenna before blaming the container, and
(b) find each sensor's MAC so you can set TP_LABELS. Reads the same code path
as the service, so a device that shows up here will decode there.

RSSI rule of thumb: same room -40..-60, through one wall -60..-80, marginal
below -90. If the loudest thing in the flat is -95, the adapter has no antenna.
"""
import sys
import threading
import time

import app


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 25.0
    threading.Thread(target=app.scanner_loop, daemon=True).start()

    deadline = time.time() + seconds
    while time.time() < deadline:
        time.sleep(0.5)
        if app.STORE.adapter_error:
            print(f"adapter error: {app.STORE.adapter_error}")
            return 1

    devices = app.STORE.snapshot_devices()
    print(f"\n=== {len(devices)} BLE devices in {seconds:.0f}s on {app.STORE.adapter} "
          f"({app.STORE.reports} reports) ===\n")
    for d in devices:
        flag = "  <<< THERMOPRO" if d["looks_thermopro"] else ""
        print(f"{d['rssi_dbm']:>5} dBm  {d['mac']}  {d['name']!r:<26} "
              f"mfr={d['manufacturer_data'] or '-'}{flag}")

    sensors = app.STORE.snapshot_sensors()
    print(f"\n=== {len(sensors)} decoded ThermoPro sensors ===\n")
    for s in sensors:
        print(f"  {s['label']:<14} {s['mac']}  "
              f"{s.get('temperature_c', '?')} C  {s.get('humidity_pct', '?')} %RH  "
              f"batt {s.get('battery_pct', '?')} %  rssi {s['rssi_dbm']}")
    if not devices:
        print("Nothing heard at all. Check the adapter is the right hciN and has an antenna.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
