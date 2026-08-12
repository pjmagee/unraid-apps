# npustat — Intel NPU dashboard tile for Unraid

Adds an **NPU** tile to the Unraid dashboard: utilization, frequency and allocated
memory, read straight from the kernel driver's sysfs interface. No binaries, no daemon,
no polling process — a PHP endpoint and 20 lines of JavaScript.

## Install

Unraid → **Plugins** → **Install Plugin**, paste:

```
https://github.com/pjmagee/unraid-apps/releases/latest/download/npustat.plg
```

Then refresh the dashboard. Tile not showing? Dashboard → **Content Manager** (the eye
icon) — custom tiles can be toggled off there.

Requires Unraid 6.12+ and a machine with an Intel NPU bound to `intel_vpu`. On anything
else the tile hides itself rather than showing zeroes.

## Why this exists

Unraid's stock GPU panel (`gpustat`) reads `intel_gpu_top`, which only sees DRM graphics
devices. An Intel NPU is a **separate PCI device** in the kernel's `accel` subsystem
(`/sys/class/accel/accelN`), not the DRM one — so no existing plugin shows it, and the
silicon looks idle because nothing is looking at it.

| sysfs file (under `/sys/class/accel/accelN/device/`) | Tile row |
|---|---|
| `npu_busy_time_us` | **NPU Load** — a cumulative counter; utilization is the busy delta over the wall-clock delta between polls |
| `npu_current_frequency_mhz` / `npu_max_frequency_mhz` | **Frequency** — reads 0 MHz while the device is runtime-suspended, which is normal |
| `npu_memory_utilization` | **Memory Allocated** — a resident model shows here even at 0% load |

Because the load figure is a delta between two samples, the **first poll after boot
reports 0%**. The previous sample lives in `/var/local/emhttp/npustat.state`, which is
tmpfs, so that resets every boot by design.

Pairs naturally with [`npu-stt`](../../containers/npu-stt) in this repo — that is what
puts load on the thing in the first place.

## How it persists

Unraid runs from RAM, so everything under `/usr/local/emhttp` is gone after a reboot.
The `.plg` sits on flash and re-extracts its payload tarball on **every boot** — that
re-extraction is the whole persistence mechanism, not a first-install step.

The payload is downloaded once from this repo's release and kept on flash. On later boots
Unraid finds it with a matching MD5 and skips the download, so a machine with no internet
still boots with the tile intact.

The payload URL is pinned to the exact version rather than `/latest/`, so an install
always resolves to the payload its `.plg` was published with — a `/latest/` URL would
hand a mismatched tarball to anyone installing midway through a release. Self-updating is
what the `pluginURL` is for, and that one *is* `/latest/`.

## Hacking on it

```bash
# on the Unraid box, from a checkout of this repo
cd plugins/npustat && ./dev-install.sh
```

Builds the payload from `src/` and applies it with the exact `tar` the boot path runs, so
a dev install is also a rehearsal of the next boot. It deliberately does **not** register
with the plugin manager — install the `.plg` properly for that, or the tile vanishes on
reboot.

Bumping `<!ENTITY version>` in `npustat.plg` is what cuts a release. CI refuses to publish
changed payload content under an already-released version, because that would break the
MD5 check on every box that already installed it.

## Version-coupling caveat

Dashboard tile markup is a dynamix *convention*, not a stable API, and it has changed
across Unraid majors — `gpustat` gates itself on `>= 6.12.0-beta5` for exactly this
reason. After a major Unraid upgrade, compare `npustat.page` against
`/usr/local/emhttp/plugins/dynamix/DashboardCustomTileExample.page-` on the box and adjust.

## Remove

Plugins → npustat → Remove. Or on the box: `plugin remove npustat.plg`.
