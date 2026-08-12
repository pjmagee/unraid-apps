# ThermoPro TP3x BLE sensors -> HTTP JSON + Prometheus.
#
# Run:
#   docker run -d --name thermopro-ble --net=host \
#     --cap-add=NET_ADMIN --cap-add=NET_RAW \
#     -e HCI_USB_ID=2357:0604 -e PORT=8102 ghcr.io/pjmagee/thermopro-ble:latest
#
# --net=host is REQUIRED and not a convenience: AF_BLUETOOTH sockets are scoped
# to the network namespace, so hci0/hci1 simply do not exist inside a bridge
# network. NET_ADMIN + NET_RAW are the full privilege requirement — this does
# NOT need --privileged, and does not need /var/run/dbus mounted, because it
# never talks to bluetoothd. (There is no bluetoothd on Unraid to talk to.)
#
# No pip install: the scanner is pure stdlib + ctypes. That keeps the image at
# the size of python-slim, and means no bleak/dbus/habluetooth dependency tree
# to break on rebuild. Decoding follows Bluetooth-Devices/thermopro-ble; see the
# comment block in app.py for why we do not simply import it.
#
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1

COPY app.py probe.py test_decode.py /app/
WORKDIR /app

# HCI_USB_ID selects the adapter by USB vendor:product and takes precedence over
# HCI_DEV. Use it: hciN is not stable. An HCI Reset tx timeout makes the kernel
# reset the USB device and re-add it as the NEXT index (hci1 -> hci2), and the
# numbering only ever climbs, so a pinned index never recovers by itself.
# 2357:0604 is the TP-Link UB500 / UB500 Plus.
#
# User-channel access is EXCLUSIVE — whichever adapter this resolves to becomes
# unusable by anything else on the host.
ENV HCI_USB_ID= \
    HCI_DEV=0 \
    PORT=8102 \
    SCAN_TYPE=1 \
    STALE_AFTER=900

EXPOSE 8102

# urllib rather than curl: adding curl would mean an apt layer for a container
# that otherwise installs nothing at all.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz', timeout=4).status==200 else 1)"

CMD ["python", "app.py"]
