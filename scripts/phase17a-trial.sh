#!/usr/bin/env bash
# Observe the pinned block pool in a disposable container. No changes to the base images.
set -euo pipefail
source serving/models.env
source serving/phase2.env
source scripts/gpu-host-functions.sh
root=/var/lib/inference-gateway
weights=$root/models/generation
name=residency-${RUN_ID,,}
job=${1:-all}
test "$GEN_REV" = "$(jq -er .revision experiments/cache-pressure.json)"
test "$GEN_MODEL" = "$(jq -er .model experiments/cache-pressure.json)"
mkdir -p "$weights"
systemctl start docker
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
grep -q 'NVIDIA L4' "$OUT/gpu.txt"
cp experiments/residency-window.json serving/{models,phase2}.env "$OUT/"
pull() { docker image inspect "$1" >/dev/null 2>&1 || docker pull "$1"; }
pull "$VLLM_IMAGE"
if [[ $(cat "$weights/.revision" 2>/dev/null || true) != "$GEN_REV" ]]; then
  docker run --rm --user 0 --entrypoint hf -v "$weights:/weights" "$VLLM_IMAGE" download \
    "$GEN_MODEL" --revision "$GEN_REV" --local-dir /weights
  echo "$GEN_REV" > "$weights/.revision"
fi
sha256sum "$weights/tokenizer.json" "$weights/config.json" > "$OUT/model.sha256"
cp "$weights/config.json" "$OUT/model-config.json"
preload_weights generation "$weights"
TZ=UTC nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,nounits \
    -lms 100 > "$OUT/device.csv" &
sampler=$!
stop_engine() {
  if docker inspect "$name" >/dev/null 2>&1; then
    docker stop --time 25 "$name" >/dev/null || docker kill "$name" >/dev/null
    docker logs "$name" > "$directory/engine.log" 2>&1
    docker rm -f "$name" >/dev/null
  fi
}
cleanup() {
  kill "$sampler" 2>/dev/null || true
  wait "$sampler" || true
  stop_engine
}
trap cleanup EXIT
run_arm() {
  local arm=$1 image=$VLLM_IMAGE version=0.35.0 mode=$1 pool uid
  local flags=(--max-num-seqs 1 --max-num-batched-tokens 2048 --block-size 64
    --enable-chunked-prefill --enable-logging-iteration-details --kv-cache-memory-bytes 4841275392)
  case "$arm" in
    lmcache|old-*) image=$CACHE_IMAGE; version=0.34.0; mode=${arm#old-} ;;
    refresh|hold) mode=native ;;
  esac
  if [[ "$arm" == lmcache ]]; then mode=lmcache-fixed; fi
  pull "$image"
  preload_weights "$arm" "$weights"
  mkdir -p "$directory"
  # Bind a copy with instrumentation appended so child engine processes see the
  # same observer. Never install packages or overwrite the installed module.
  pool=$(docker run --rm --entrypoint python3 "$image" -c '
from importlib import metadata, util
from pathlib import Path
import sys
assert metadata.version("vllm").split("+")[0] == sys.argv[1]
print(Path(util.find_spec("vllm").origin).parent / "v1/core/block_pool.py")' "$version")
  docker run --rm --entrypoint cat "$image" "$pool" > "$directory/block_pool.txt"
  cp "$directory/block_pool.txt" "$PWD/pool-$arm.py"
  printf '\nimport runpy\nrunpy.run_path("/bench/benchmarks/residency_pool.py")["install"](BlockPool)\n' >> "$PWD/pool-$arm.py"
  uid=$(docker run --rm --entrypoint id "$image" -u)
  chown "$uid" "$directory"
  docker run -d --name "$name" --gpus all --shm-size 4g --ulimit memlock=-1 --ulimit stack=67108864 \
    -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1 \
    -e INFERENCE_LAB_GENERATION_URL=http://127.0.0.1:8000 -p 127.0.0.1:8001:8000 \
    -v "$root/models:/models:ro" -v "$PWD:/bench:ro" -v "$directory:/out" -w /bench \
    -v "$PWD/pool-$arm.py:$pool:ro" --entrypoint bash "$image" \
    serving/phase2-engine.sh "$mode" 16640 8 256 "${flags[@]}" >/dev/null
  wait_engine "$name"
  docker exec "$name" python3 -u benchmarks/residency_trial.py "$arm"
  test "$(wc -l < "$directory/pool.jsonl")" -eq 12
}
for arm in native hold refresh off old-native lmcache old-off; do
  [[ "$job" == all || "$job" == "$arm" ]] || continue
  echo "$(date -u +%FT%TZ) starting $arm"
  directory=$OUT/$arm
  run_arm "$arm"
  stop_engine
  echo "$(date -u +%FT%TZ) completed $arm"
  aws s3 sync "$directory" "$ARTIFACT_URI/$arm" --only-show-errors
done
