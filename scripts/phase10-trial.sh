#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
source serving/phase10.env
source scripts/gpu-host-functions.sh
export LAB_MODELS=/var/lib/inference-gateway/models
weights="$LAB_MODELS/generation"
cache=/var/lib/inference-gateway/phase10-compiler-cache
name="sglang-${RUN_ID,,}"
job=${1:-all}
test "$GEN_REV" = "$(jq -er .revision experiments/cache-pressure.json)"
test "$GEN_MODEL" = "$(jq -er .model experiments/cache-pressure.json)"
mkdir -p "$weights" "$cache"
systemctl start docker
nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap --format=csv > "$OUT/gpu.txt"
docker image inspect "$SGLANG_IMAGE" >/dev/null 2>&1 || docker pull "$SGLANG_IMAGE"
docker run --rm --gpus all --entrypoint python3 "$SGLANG_IMAGE" -c '
import sys, torch, transformers, sglang, httpx
print(sglang.__version__, torch.__version__, transformers.__version__, torch.version.cuda)
print(torch.cuda.get_device_name(), torch.cuda.get_device_capability())
assert "L4" in torch.cuda.get_device_name() and torch.cuda.is_bf16_supported()
assert sglang.__version__ == sys.argv[1]' "$SGLANG_VERSION" > "$OUT/versions.txt"
if [[ ! -f "$weights/.phase10-revision" || "$(cat "$weights/.phase10-revision")" != "$GEN_REV" ]]; then
  docker run --rm --user 0 -v "$weights:/weights" --entrypoint python3 "$SGLANG_IMAGE" -c '
import sys
from huggingface_hub import snapshot_download
snapshot_download(repo_id=sys.argv[1],revision=sys.argv[2],local_dir="/weights")' "$GEN_MODEL" "$GEN_REV"
  echo "$GEN_REV" > "$weights/.phase10-revision"
fi
cp "$weights/config.json" "$OUT/model-config.json"
sha256sum "$weights/tokenizer.json" > "$OUT/tokenizer.sha256"
preload_weights phase10
stop_engine() {
  if docker inspect "$name" >/dev/null 2>&1; then
    docker stop --time 30 "$name" >/dev/null || docker kill "$name" >/dev/null
    docker logs "$name" > "$OUT/$arm-engine.log" 2>&1
    docker rm "$name" >/dev/null
  fi
}
cleanup() {
  kill "$sampler" 2>/dev/null || true
  wait "$sampler" || true
  stop_engine
}
TZ=UTC nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
trap cleanup EXIT
run_arm() {
  local context=8448 slots=8 capacity=76800 flags=() uid
  case "$arm" in
    radix|hicache)
      slots=16
      capacity=18432
      if [[ "$arm" == hicache ]]; then
        flags+=(--enable-hierarchical-cache --hicache-size 8 --hicache-write-policy write_through
          --hicache-io-backend direct --hicache-mem-layout page_first_direct)
      fi ;;
    mixed|separate)
      flags+=(--disable-radix-cache)
      if [[ "$arm" == mixed ]]; then flags+=(--enable-mixed-chunk); fi ;;
    lpm|priority)
      context=18432
      flags+=(--enable-mixed-chunk)
      if [[ "$arm" == lpm ]]; then
        flags+=(--schedule-policy lpm)
      else
        flags+=(--schedule-policy fcfs --enable-priority-scheduling --schedule-low-priority-values-first
          --priority-scheduling-preemption-threshold 0)
      fi ;;
  esac
  mkdir "$OUT/$arm" || return 1
  docker run -d --name "$name" --gpus all --shm-size 4g --ulimit memlock=-1 --ulimit stack=67108864 \
    -p 127.0.0.1:8001:8000 -e HF_HUB_OFFLINE=1 -e INFERENCE_LAB_GENERATION_URL=http://127.0.0.1:8000 \
    -v "$LAB_MODELS:/models:ro" -v "$cache:/root/.cache" -v "$PWD:/bench:ro" -v "$OUT/$arm:/out" -w /bench \
    --entrypoint python3 "$SGLANG_IMAGE" -m sglang.launch_server --model-path /models/generation \
    --host 0.0.0.0 --port 8000 --served-model-name qwen --dtype bfloat16 --attention-backend triton \
    --disable-prefill-cuda-graph --disable-decode-cuda-graph --enable-metrics --incremental-streaming-output \
    --context-length "$context" --max-running-requests "$slots" --mem-fraction-static 0.86 \
    --max-total-tokens "$capacity" --page-size 64 --chunked-prefill-size 2048 --max-prefill-tokens 2048 \
    --stream-interval 1 "${flags[@]}" >/dev/null || return 1
  wait_engine "$name" || return 1
  uid=$(docker exec "$name" id -u) || return 1
  chown "$uid" "$OUT/$arm" || return 1
  docker exec "$name" python3 -u benchmarks/sglang_trial.py "$arm" /out
}
failed=0
for arm in radix hicache separate mixed lpm priority; do
  if [[ "$job" != all && "$job" != "$arm" ]]; then continue; fi
  echo "Starting $arm"
  if run_arm; then echo "Completed $arm"; else echo "Failed $arm"; failed=1; fi
  stop_engine
  aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors
  if [[ "$failed" == 1 && "$arm" == radix ]]; then break; fi
done
exit "$failed"
