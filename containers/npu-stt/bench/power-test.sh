#!/bin/bash
# Measure CPU-package power while transcribing on each device.
#
# Run on the UNRAID HOST, not in a container: /sys/class/powercap/* are symlinks
# into /sys/devices/virtual/powercap and energy_uj is root-mode-400, so
# in-container reads fail even as root.
#
# RAPL package-0 covers cores + iGPU + NPU (all on-package), so the meaningful
# figure is the delta over measured idle, not the absolute.
#
# Usage: MODEL=OpenVINO/whisper-small-int8-ov ITERS=20 bash power-test.sh
RAPL=/sys/class/powercap/intel-rapl:0/energy_uj
ITERS="${ITERS:-50}"
MODEL="${MODEL:-OpenVINO/distil-whisper-large-v3-int8-ov}"
DEVS="${DEVS:-NPU CPU}"
AUDIO_DIR="${AUDIO_DIR:-./bench-audio}"
MODEL_DIR="${MODEL_DIR:-./bench-models}"
IMAGE="${IMAGE:-npu-whisper}"
SLUG=$(echo "$MODEL" | tr '/:' '__')

watts() { awk -v a="$1" -v b="$2" -v c="$3" -v d="$4" \
  'BEGIN{printf "%.1f", ((b-a)/1000000)/((d-c)/1000000000)}'; }

echo "model: $MODEL   iters: $ITERS"
echo "== idle baseline (15s) =="
E0=$(cat $RAPL); T0=$(date +%s%N); sleep 15; E1=$(cat $RAPL); T1=$(date +%s%N)
IDLE=$(watts $E0 $E1 $T0 $T1)
echo "idle: ${IDLE} W"

for DEV in $DEVS; do
  echo "== $DEV =="
  E0=$(cat $RAPL); T0=$(date +%s%N)
  docker run --rm --device /dev/accel/accel0 \
    -v "$AUDIO_DIR":/audio:ro -v "$MODEL_DIR":/models \
    -e DEVICES=$DEV -e ITERS=$ITERS -e MODEL_ID="$MODEL" \
    "$IMAGE" >/tmp/bench-$SLUG-$DEV.log 2>&1
  E1=$(cat $RAPL); T1=$(date +%s%N)
  W=$(watts $E0 $E1 $T0 $T1)
  echo "pkg: ${W} W (delta $(awk -v w="$W" -v i="$IDLE" 'BEGIN{printf "%+.1f", w-i}') W over idle)"
  grep -E "per clip|FAILED" /tmp/bench-$SLUG-$DEV.log || tail -3 /tmp/bench-$SLUG-$DEV.log
done
