# OpenAI-compatible Whisper STT on an Intel Arrow Lake / Meteor Lake NPU.
#
# Run:
#   docker run -d --name npu-stt --device /dev/accel/accel0 -p 8101:8101 \
#     -v /path/to/models:/models ghcr.io/pjmagee/npu-stt:latest
#
# No PyTorch: uses pre-converted OpenVINO IR models from the HF OpenVINO org,
# which keeps the image ~1 GB instead of ~6 GB.
#
FROM ubuntu:24.04

ARG NPU_DRIVER_VERSION=v1.35.0
ARG NPU_TARBALL=https://github.com/intel/linux-npu-driver/releases/download/v1.35.0/linux-npu-driver-v1.35.0.20260722-29947505341-ubuntu2404.tar.gz

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1
# THE critical line: the level-zero loader does not auto-discover the NPU
# driver, so OpenVINO reports only ['CPU'] without this. Everything else can be
# installed perfectly and the NPU still stays invisible.
ENV ZE_ENABLE_ALT_DRIVERS=/usr/lib/x86_64-linux-gnu/libze_intel_npu.so.1

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl python3 python3-pip libtbb12 ffmpeg \
 && rm -rf /var/lib/apt/lists/*

# Intel NPU userspace: driver compiler + firmware + level-zero NPU backend.
RUN mkdir -p /tmp/npu && cd /tmp/npu \
 && curl -fsSL "${NPU_TARBALL}" -o npu.tar.gz \
 && tar -xf npu.tar.gz \
 && (dpkg -i ./*.deb || (apt-get update && apt-get install -y -f --no-install-recommends)) \
 && rm -rf /tmp/npu /var/lib/apt/lists/*

# level-zero loader itself
RUN apt-get update \
 && apt-get install -y --no-install-recommends libze1 \
 && rm -rf /var/lib/apt/lists/*

RUN pip3 install --no-cache-dir --break-system-packages \
      openvino-genai huggingface_hub \
      fastapi uvicorn python-multipart

# OpenTelemetry, in its own layer so the heavy NPU layers above stay cached.
# proto-http rather than grpc: 4318 is the leg proven to work against the SigNoz
# AIO on this host.
RUN pip3 install --no-cache-dir --break-system-packages \
      opentelemetry-distro \
      opentelemetry-exporter-otlp-proto-http \
      opentelemetry-instrumentation-fastapi \
      opentelemetry-instrumentation-asgi

COPY app.py /app/app.py
WORKDIR /app

ENV MODEL_ID=OpenVINO/distil-whisper-large-v3-int8-ov \
    MODEL_DIR=/models/whisper \
    DEVICE=NPU \
    PORT=8101

# OpenTelemetry is INSTALLED but OFF by default. A published image must not try to
# reach an endpoint the operator never configured: the exporter would retry against
# 172.17.0.1 on a host with nothing listening there and fill the log with it.
#
# To enable, point OTEL_EXPORTER_OTLP_ENDPOINT at your collector's BASE url -- the
# Python SDK appends /v1/traces and /v1/metrics itself, unlike apps that pass the
# endpoint straight into an exporter constructor -- and flip the exporters to otlp.
# Leave OTEL_LOGS_EXPORTER=none if your collector already tails container stdout,
# otherwise every line is ingested twice.
ENV OTEL_SERVICE_NAME=npu-stt \
    OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \
    OTEL_TRACES_EXPORTER=none \
    OTEL_METRICS_EXPORTER=none \
    OTEL_LOGS_EXPORTER=none

EXPOSE 8101
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8101/health || exit 1

# opentelemetry-instrument wraps uvicorn and auto-instruments FastAPI, giving a
# span per request to /v1/audio/transcriptions with its duration and status.
CMD ["sh", "-c", "opentelemetry-instrument uvicorn app:app --host 0.0.0.0 --port ${PORT}"]
