#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
model=/var/lib/inference-gateway/models/decision
mkdir -p "$model"
systemctl start docker
docker build -t inference-phase8-decider serving/decision > "$OUT/build.log" 2>&1
docker run --rm --entrypoint hf -v "$model:/weights" inference-phase8-decider download \
  "$DEC_MODEL" --revision "$DEC_REV" --local-dir /weights
for file in decision_config.json tokenizer.json readout.safetensors model.safetensors; do
  test -s "$model/$file"
done
echo "$DEC_REV" > "$model/.phase8-revision"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
