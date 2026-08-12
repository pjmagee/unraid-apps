"""OpenAI-compatible speech-to-text served from an Intel NPU via OpenVINO GenAI.

Implements the subset of the OpenAI audio API that matters for a local voice
pipeline: `POST /v1/audio/transcriptions` returning `json` or `verbose_json`.
Anything that already speaks to a local Whisper server can be pointed here.

Why the NPU: measured on a Core Ultra 9 285K (distil-whisper-large-v3-int8,
9.5s clip), NPU and CPU transcribe at the same 6.7x realtime, but the NPU draws
+11 W over idle against the CPU's +114 W. Same words, a tenth of the power, and
a discrete GPU stays free for other work.

One behavioural difference from faster-whisper backends, documented rather than
hidden: faster-whisper reports per-segment `no_speech_prob`, OpenVINO GenAI does
not. If your caller filters hallucinated segments on that field, that filter goes
inert against this backend. See README.md.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import time

import numpy as np
import openvino as ov
import openvino_genai as ov_genai
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse

MODEL_ID = os.environ.get("MODEL_ID", "OpenVINO/distil-whisper-large-v3-int8-ov")
MODEL_DIR = os.environ.get("MODEL_DIR", "/models/whisper")
DEVICE = os.environ.get("DEVICE", "NPU")
# Whisper is trained on 16 kHz mono; callers often send 48 kHz, so always resample.
TARGET_SR = 16000

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("npu-stt")

app = FastAPI(title="npu-stt", version="1.0.0")

# WhisperPipeline is not thread-safe and the NPU is a single device: serialise.
_lock = asyncio.Lock()
_pipe: ov_genai.WhisperPipeline | None = None
_ready = False


def _resolve_model_dir() -> str:
    """Use a pre-baked model if present, else pull it once from the Hub."""
    if os.path.isfile(os.path.join(MODEL_DIR, "openvino_encoder_model.xml")):
        return MODEL_DIR
    from huggingface_hub import snapshot_download

    log.info("fetching %s -> %s", MODEL_ID, MODEL_DIR)
    return snapshot_download(MODEL_ID, local_dir=MODEL_DIR)


@app.on_event("startup")
def _load() -> None:
    global _pipe, _ready
    devices = ov.Core().available_devices
    log.info("openvino %s devices=%s", ov.__version__, devices)
    if DEVICE not in devices:
        # Loud, because the usual cause is a missing ZE_ENABLE_ALT_DRIVERS.
        log.error(
            "device %s not available (have %s). If NPU is missing, set "
            "ZE_ENABLE_ALT_DRIVERS=/usr/lib/x86_64-linux-gnu/libze_intel_npu.so.1 "
            "and pass --device /dev/accel/accel0",
            DEVICE,
            devices,
        )
        raise RuntimeError(f"device {DEVICE} unavailable")

    path = _resolve_model_dir()
    t0 = time.time()
    _pipe = ov_genai.WhisperPipeline(path, DEVICE)
    log.info("compiled %s on %s in %.1fs", MODEL_ID, DEVICE, time.time() - t0)
    _ready = True


def _decode_audio(raw: bytes) -> tuple[np.ndarray, float]:
    """Any container/codec -> float32 mono 16 kHz, via ffmpeg.

    Callers usually send PCM16 WAV, but decoding through ffmpeg means webm/ogg/mp3
    uploads work too, matching what other local Whisper servers accept.
    """
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", "pipe:0",
         "-f", "s16le", "-ac", "1", "-ar", str(TARGET_SR), "pipe:1"],
        input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise HTTPException(400, f"could not decode audio: {proc.stderr.decode()[:200]}")
    audio = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, len(audio) / TARGET_SR


@app.get("/health")
def health() -> JSONResponse:
    code = 200 if _ready else 503
    return JSONResponse({"status": "ok" if _ready else "loading",
                         "device": DEVICE, "model": MODEL_ID}, status_code=code)


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list",
            "data": [{"id": MODEL_ID, "object": "model", "owned_by": "openvino"}]}


# response_model=None: this returns either JSON or plain text depending on
# response_format, which FastAPI cannot express as a single response model.
@app.post("/v1/audio/transcriptions", response_model=None)
async def transcriptions(
    file: UploadFile = File(...),
    model: str = Form(default=""),
    response_format: str = Form(default="json"),
    language: str = Form(default=""),
    # Accepted and ignored: the gate sends these, and rejecting them would make
    # it retry (or go deaf) for no benefit. faster-whisper's VAD has no
    # OpenVINO GenAI equivalent.
    prompt: str = Form(default=""),
    vad_filter: str = Form(default=""),
    temperature: str = Form(default=""),
) -> JSONResponse | PlainTextResponse:
    if not _ready or _pipe is None:
        raise HTTPException(503, "model still loading")

    audio, duration = _decode_audio(await file.read())
    if audio.size == 0:
        raise HTTPException(400, "empty audio")

    kwargs: dict = {"return_timestamps": True}
    if language:
        # OpenVINO GenAI wants the Whisper token form, e.g. "<|en|>".
        kwargs["language"] = language if language.startswith("<|") else f"<|{language}|>"

    t0 = time.time()
    async with _lock:
        result = await asyncio.to_thread(lambda: _pipe.generate(audio, **kwargs))
    infer = time.time() - t0

    text = str(result).strip()
    segments = []
    for i, chunk in enumerate(getattr(result, "chunks", None) or []):
        segments.append({
            "id": i,
            "start": float(getattr(chunk, "start_ts", 0.0) or 0.0),
            "end": float(getattr(chunk, "end_ts", 0.0) or 0.0),
            "text": str(getattr(chunk, "text", "")),
            # no_speech_prob deliberately absent — see module docstring.
        })
    if not segments and text:
        segments = [{"id": 0, "start": 0.0, "end": duration, "text": text}]

    log.info("transcribed %.2fs in %.2fs (%.1fx realtime) on %s",
             duration, infer, duration / infer if infer else 0.0, DEVICE)

    if response_format == "text":
        return PlainTextResponse(text)
    if response_format == "verbose_json":
        return JSONResponse({
            "task": "transcribe",
            "language": language or "en",
            "duration": round(duration, 3),
            "text": text,
            "segments": segments,
        })
    return JSONResponse({"text": text})
