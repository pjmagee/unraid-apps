# npu-stt

OpenAI-compatible speech-to-text on an **Intel NPU**, via OpenVINO GenAI. No PyTorch, no
CUDA, no GPU.

```bash
docker run -d --name npu-stt --restart unless-stopped \
  --device /dev/accel/accel0 \
  -p 8101:8101 \
  -v /path/to/models:/models \
  ghcr.io/pjmagee/npu-stt:latest
```

## The one thing that will cost you an evening

```
ZE_ENABLE_ALT_DRIVERS=/usr/lib/x86_64-linux-gnu/libze_intel_npu.so.1
```

The level-zero loader **does not auto-discover** the NPU driver. Without this,
`openvino.Core().available_devices` returns `['CPU']` — with the kernel driver bound,
firmware present, `/dev/accel/accel0` passed through, all three Intel `.deb`s installed,
and `libopenvino_intel_npu_plugin.so` sitting right there on disk. Everything looks
correct and nothing works, with no error to search for.

With it: `['CPU', 'NPU'] → Intel(R) AI Boost`.

It is baked into the image, so you only need to know this if you are building your own.

## Requirements

A recent kernel with `intel_vpu` — nothing else. Verified on Unraid 7.3 (kernel 6.18):

| Check | Expected |
|---|---|
| PCI | `Processing accelerators: Intel ... NPU` |
| Driver | `intel_vpu` bound to the device |
| Firmware | `/lib/firmware/intel/vpu/vpu_40xx_v1.bin` |
| Device node | `/dev/accel/accel0` |

No privileged mode. The device node is typically `root:root 0600`, so either run the
container as root or adjust the node's group.

First start downloads the model (~1.5 GB) and compiles it for the NPU — about **70 s**,
which is why the healthcheck allows a 180 s start period. Later starts still recompile:
the NPU has no persistent kernel cache here.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `MODEL_ID` | `OpenVINO/distil-whisper-large-v3-int8-ov` | Any OpenVINO IR Whisper from the HF `OpenVINO` org |
| `MODEL_DIR` | `/models/whisper` | Mount a volume here or re-download every start |
| `DEVICE` | `NPU` | `CPU` or `GPU` also work — useful for A/B |
| `PORT` | `8101` | |

OpenTelemetry is installed but **off**. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to your
collector's *base* URL and flip `OTEL_TRACES_EXPORTER` / `OTEL_METRICS_EXPORTER` to
`otlp`. The Python SDK appends `/v1/traces` and `/v1/metrics` itself — a full path here
is a common and confusing mistake. Leave `OTEL_LOGS_EXPORTER=none` if your collector
already tails container stdout, or every line is ingested twice.

## API

| Endpoint | Notes |
|---|---|
| `POST /v1/audio/transcriptions` | multipart `file` (**not** `audio`), `model`, `response_format`, optional `language` / `prompt` |
| `GET /health` | 503 while the model compiles, 200 after |
| `GET /v1/models` | the loaded model |

`response_format=verbose_json` returns `{task, language, duration, text, segments[]}`.
Any container format works — ffmpeg decodes to 16 kHz mono first — so 48 kHz PCM16 WAV
is fine.

## Measured

RAPL package-0, 9.49 s clip, `distil-whisper-large-v3-int8`, Core Ultra 9 285K:

| | Speed | Power over idle | Energy per clip |
|---|---|---|---|
| **NPU** | 1420 ms (6.7× realtime) | **+11.3 W** | ~16 J |
| **CPU** | 1413 ms (6.7× realtime) | +114.2 W | ~161 J |

Identical transcript, identical speed, a tenth of the power. Smaller models on NPU:
`whisper-small-int8` 520 ms (+17.2 W), `whisper-base-int8` 209 ms (+13.0 W).

Reproduce with [`bench/power-test.sh`](bench/power-test.sh). **Read RAPL from the host,
not from inside a container** — `/sys/class/powercap/*` are symlinks into
`/sys/devices/virtual/powercap` and `energy_uj` is mode 400, so in-container reads fail
even as root.

## Trade-offs worth knowing before you switch

**Latency is constant, not proportional.** ~1.5 s end-to-end regardless of utterance
length — 1.42 s for a 2 s clip, 1.49 s for a 9.5 s one — because Whisper pads to a fixed
30 s window. A GPU running faster-whisper will beat it (~0.2 s). If that matters more
than accuracy, `OpenVINO/whisper-small-int8-ov` gets you to ~0.5 s.

**No `no_speech_prob`.** faster-whisper reports it per segment; OpenVINO GenAI does not.
If your caller filters hallucinated segments on that field, that filter silently becomes
a no-op against this backend. Re-test anything that depended on it.

## Not for LLMs

`DEVICE_ARCHITECTURE = 3720` — a Meteor-Lake-class NPU, roughly 11–13 TOPS, not the
48-TOPS NPU 4 in newer mobile parts. A discrete GPU has an order of magnitude more
compute. Ollama and llama.cpp have no NPU backend at all. This silicon is well suited to
small always-on models; keep LLM inference elsewhere.
