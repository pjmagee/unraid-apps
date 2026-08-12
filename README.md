# unraid-apps

Containers, templates and notes for things I run on [Unraid](https://unraid.net) that
did not already exist in a usable form. Everything here is published to GHCR, so your
server pulls an image instead of building one.

Nothing in here *requires* Unraid — they are ordinary containers, and the Community
Applications templates are a convenience on top.

## Containers

| Image | What it does | Platforms |
|---|---|---|
| [`npu-stt`](containers/npu-stt/) | OpenAI-compatible Whisper speech-to-text on an **Intel NPU** via OpenVINO. Same speed as CPU, a tenth of the power. | `amd64` |
| [`thermopro-ble`](containers/thermopro-ble/) | ThermoPro TP35x temperature/humidity sensors → JSON + Prometheus, over a **raw HCI socket** with no BlueZ. | `amd64`, `arm64` |

```bash
docker pull ghcr.io/pjmagee/npu-stt:latest
docker pull ghcr.io/pjmagee/thermopro-ble:latest
```

Both are built by [GitHub Actions](.github/workflows/publish-containers.yml) on every
push and weekly, so a dead upstream URL or a base-image CVE surfaces on a schedule
rather than at the moment you urgently need a rebuild.

**Pin to a digest or a version tag in production**, not `latest`. Every build also
publishes `sha-<commit>`.

## Plugins

| Plugin | What it does |
|---|---|
| [`npustat`](plugins/npustat/) | Dashboard tile for an **Intel NPU** — utilization, frequency, allocated memory. Unraid's stock GPU panel cannot see it: an NPU is an `accel` device, not a DRM one. |

Unraid → **Plugins** → **Install Plugin**:

```
https://github.com/pjmagee/unraid-apps/releases/latest/download/npustat.plg
```

## Unraid templates

[`templates/`](templates/) holds Community Applications templates for the above. To use
them before they are anywhere official, add this repo as a template source in the Unraid
Docker tab → **Add Container** → *Template repositories*:

```
https://github.com/pjmagee/unraid-apps
```

## Why these two exist

**`npu-stt`** — most Intel NPUs in home servers do nothing at all, because the popular
inference stacks have no NPU backend: Ollama and llama.cpp have none, and OpenVINO is
the only route in. For always-on speech-to-text it turns out to be exactly the right
piece of silicon: measured on a Core Ultra 9 285K, NPU and CPU both transcribe at 6.7×
realtime, but the NPU draws **+11 W over idle against the CPU's +114 W**. Same words, a
tenth of the energy, and your GPU stays free.

There is also one environment variable that costs people an entire evening, documented
loudly in [its README](containers/npu-stt/README.md).

**`thermopro-ble`** — the usual way to read BLE sensors on Linux is `bleak`, whose Linux
backend is a D-Bus client of `bluetoothd`. Unraid has **no BlueZ userspace at all** — no
`bluetoothd`, no `bluetoothctl`, no `hciconfig` — so the usual way does not work, and
the usual workaround is to run a second dbus + bluetoothd inside a container just to
listen to broadcasts. This drives the controller directly over an HCI user channel in
about 120 lines of standard library, and installs **no Python packages whatsoever**.

## Licence

[MIT](LICENSE). These are things that were annoying to work out; if they save you the
same evening, that is the entire point.

Decoding in `thermopro-ble` follows
[Bluetooth-Devices/thermopro-ble](https://github.com/Bluetooth-Devices/thermopro-ble),
reimplemented rather than imported — see that container's README for why, and for the
test that keeps the reimplementation honest.
