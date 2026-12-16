#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
root=/var/lib/inference-gateway
models=$root/models
mkdir -p "$models/decision" "$models/generation"
systemctl start docker
docker build -t inference-phase7-decider serving/decision > "$OUT/decision-build.log" 2>&1 &
build=$!
docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker pull "$VLLM_IMAGE"
for mode in decision generation; do
  model=$DEC_MODEL
  revision=$DEC_REV
  if [[ $mode == generation ]]; then model=$GEN_MODEL; revision=$GEN_REV; fi
  docker run --rm --entrypoint hf -v "$models/$mode:/weights" "$VLLM_IMAGE" download \
      "$model" --revision "$revision" --local-dir /weights
  test -s "$models/$mode/config.json"
  test -s "$models/$mode/tokenizer.json"
done
wait "$build"
test -s "$models/decision/readout.safetensors"
test -s "$models/decision/model.safetensors"
compgen -G "$models/generation/*.safetensors" >/dev/null
docker image inspect --format '{{.Id}}' inference-phase7-decider > "$OUT/decision-image.txt"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
echo ready > "$models/.phase7-ready"
