"""Benchmark OpenVINO Whisper across devices, including package power via RAPL.

Deliberately avoids librosa+soundfile: reads a 16 kHz mono PCM wav with the stdlib.
RAPL package-0 covers cores + iGPU + NPU (all on-package), so the meaningful figure
is the delta over measured idle, not the absolute.
"""
import os
import sys
import time
import wave

import numpy as np
import openvino as ov
import openvino_genai as ov_genai
from huggingface_hub import snapshot_download

MODEL_ID = os.environ.get("MODEL_ID", "OpenVINO/whisper-base-int8-ov")
AUDIO = os.environ.get("AUDIO", "/audio/sample.wav")
DEVICES = os.environ.get("DEVICES", "NPU,CPU").split(",")
ITERS = int(os.environ.get("ITERS", "20"))
RAPL = "/sys/class/powercap/intel-rapl:0/energy_uj"


def energy_j():
    try:
        with open(RAPL) as fh:
            return int(fh.read().strip()) / 1_000_000.0
    except Exception:
        return None


def read_wav(path):
    with wave.open(path, "rb") as w:
        if w.getnchannels() != 1 or w.getframerate() != 16000 or w.getsampwidth() != 2:
            raise SystemExit("need 16kHz mono 16-bit wav")
        frames = w.readframes(w.getnframes())
        secs = w.getnframes() / 16000.0
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0, secs


def measure_idle(seconds=5.0):
    e0 = energy_j()
    if e0 is None:
        return None
    time.sleep(seconds)
    return (energy_j() - e0) / seconds


def main():
    print("openvino  :", ov.__version__)
    print("available :", ov.Core().available_devices)
    audio, secs = read_wav(AUDIO)
    print(f"audio     : {secs:.2f}s   model: {MODEL_ID}   iters: {ITERS}")

    path = snapshot_download(MODEL_ID, local_dir="/models/whisper")

    idle_w = measure_idle()
    if idle_w is not None:
        print(f"idle pkg  : {idle_w:.1f} W (baseline)")

    for dev in [d.strip() for d in DEVICES if d.strip()]:
        print(f"\n=== {dev} ===")
        try:
            pipe = ov_genai.WhisperPipeline(path, dev)
            pipe.generate(audio)  # warm

            e0, t0 = energy_j(), time.time()
            for _ in range(ITERS):
                out = pipe.generate(audio)
            elapsed = time.time() - t0
            used = (energy_j() - e0) if e0 is not None else None

            per = elapsed / ITERS
            print(f"per clip  : {per*1000:.0f} ms   ({secs/per:.1f}x realtime)")
            if used is not None:
                watts = used / elapsed
                print(f"pkg power : {watts:.1f} W total"
                      + (f"  ({watts - idle_w:+.1f} W over idle)" if idle_w else ""))
                print(f"energy    : {used/ITERS:.2f} J per {secs:.1f}s clip")
            print(f"text      : {str(out).strip()[:100]}")
        except Exception as exc:
            print(f"FAILED    : {type(exc).__name__}: {str(exc)[:300]}")


if __name__ == "__main__":
    sys.exit(main())
