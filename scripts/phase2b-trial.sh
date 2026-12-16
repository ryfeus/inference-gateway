#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
source serving/phase2.env
source scripts/gpu-host-functions.sh
export LAB_MODELS=/var/lib/inference-gateway/models
weights="$LAB_MODELS/generation"
name="pressure-${RUN_ID,,}"
job=${1:-all}
config=experiments/cache-pressure.json
test "$GEN_REV" = "$(jq -er .revision "$config")"
test "$GEN_MODEL" = "$(jq -er .model "$config")"
mkdir -p "$weights"
systemctl start docker
nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap --format=csv > "$OUT/gpu.txt"
lsblk -o NAME,TYPE,SIZE,MODEL,MOUNTPOINT > "$OUT/storage.txt"
preflight() {
  docker image inspect "$2" >/dev/null 2>&1 || docker pull "$2"
  docker run --rm --gpus all --entrypoint python3 "$2" -c '
import torch, vllm, transformers
print(vllm.__version__, torch.__version__, transformers.__version__, torch.version.cuda)
print(torch.cuda.get_device_name(),torch.cuda.get_device_capability())' > "$OUT/$1-version.txt"
  docker run --rm --gpus all --entrypoint vllm "$2" serve --help=all > "$OUT/$1-options.txt"
}
if [[ "$job" != old-* && "$job" != lmcache ]]; then
  preflight current "$VLLM_IMAGE"
  source_image=$VLLM_IMAGE
else
  source_image=$CACHE_IMAGE
  preflight old "$CACHE_IMAGE"
fi
if [[ ! -s "$weights/.phase2b-revision" || "$(cat "$weights/.phase2b-revision")" != "$GEN_REV" ]]; then
  docker run --rm --entrypoint hf -v "$weights:/weights" "$source_image" download \
    "$GEN_MODEL" --revision "$GEN_REV" --local-dir /weights
  echo "$GEN_REV" > "$weights/.phase2b-revision"
fi
cp "$weights/config.json" "$OUT/model-config.json"
sha256sum "$weights/tokenizer.json" > "$OUT/tokenizer.sha256"
preload_weights initial
cache=/var/lib/inference-gateway/phase2b-compiler-cache
mkdir -p "$cache"
opts=(--gpus all --shm-size 3g --ulimit memlock=-1 --ulimit stack=67108864
      -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1
      -e INFERENCE_LAB_GENERATION_URL=http://127.0.0.1:8000
      -v "$LAB_MODELS:/models:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench)
stop_engine() {
  if docker inspect "$name" >/dev/null 2>&1; then
    # Let the server flush its last scheduler iterations before copying logs.
    docker stop --time 30 "$name" >/dev/null || docker kill "$name" >/dev/null
    docker logs "$name" > "$OUT/$mode-engine.log" 2>&1
    docker rm -f "$name" >/dev/null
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
snapshot() { aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors; }
probe_fp8() {
  grep -q -- '--kv-cache-dtype' "$OUT/current-options.txt" &&
    grep -q 'fp8' "$OUT/current-options.txt" &&
    docker run --rm --gpus all --entrypoint python3 "$VLLM_IMAGE" -c '
import torch
from vllm.config.cache import CacheConfig
name=torch.cuda.get_device_name()
assert "L4" in name and torch.cuda.get_device_capability()>=(8,9)
assert CacheConfig(cache_dtype="fp8").cache_dtype=="fp8"
x=torch.tensor([0.5,1.,2.],device="cuda")
assert torch.equal(x,x.to(torch.float8_e4m3fn).float())
print(name,"fp8 round trip and engine configuration passed")'
}
run_server() {
  local engine=$1 flags=() args=() family
  case "$engine" in
    old-*|lmcache)
      family=old
      args=(--entrypoint bash "$CACHE_IMAGE" serving/phase2-engine.sh "${engine#old-}" 33792 8 256) ;;
    *)
      family=current
      args=(-v "$cache:/root/.cache" "$VLLM_IMAGE" /models/generation --served-model-name qwen
        --dtype bfloat16 --enforce-eager --max-model-len 8448 --max-num-seqs 16
        --max-num-batched-tokens 2048 --enable-chunked-prefill --enable-prompt-tokens-details
        --kv-cache-memory-bytes "$(jq -er .kv_bytes "$config")" --kv-cache-metrics --kv-cache-metrics-sample 1)
      if [[ "$engine" == off ]]; then flags+=(--no-enable-prefix-caching); else flags+=(--enable-prefix-caching); fi
      if [[ "$engine" == fp8 ]]; then flags+=(--kv-cache-dtype fp8); fi ;;
  esac
  if [[ $family == current ]] || grep -q -- '--enable-logging-iteration-details' "$OUT/$family-options.txt"; then
    flags+=(--enable-logging-iteration-details)
  fi
  docker run -d --name "$name" "${opts[@]}" -p 127.0.0.1:8001:8000 \
    "${args[@]}" "${flags[@]}" >/dev/null || return 1
  wait_engine "$name" || return 1
  # The pinned LMCache image runs as a non-root user. Keep the rest of the
  # evidence directory owned by the launcher, including all earlier arms.
  local uid path
  uid=$(docker exec "$name" id -u) || return 1
  for path in "$OUT/$engine-settings.json" "$OUT/$engine-metrics.jsonl.gz" "$OUT/$engine.jsonl"; do
    (set -C; umask 077; : > "$path") || return 1
    chown "$uid" "$path" || return 1
  done
  docker exec "$name" python3 benchmarks/cache_pressure.py "$engine" /out
}
run_tiers() {
  local disk=/opt/dlami/nvme device mount=() extra=()
  if mountpoint -q "$disk"; then
    device=$(findmnt -no SOURCE -T "$disk")
    if lsblk -ns -o MODEL "$device" | grep -qi 'Instance Storage'; then
      mkdir -p "$disk/$name"
      mount=(-v "$disk/$name:/scratch")
      extra=(--nvme /scratch)
      echo "instance-store direct IO" > "$OUT/nvme.txt"
    fi
  fi
  docker run --rm "${opts[@]}" "${mount[@]}" --entrypoint python3 "$VLLM_IMAGE" \
    benchmarks/cache_tiers.py build "${extra[@]}" || return 1
  if [[ ${#mount[@]} -gt 0 ]]; then
    docker run --rm "${opts[@]}" "${mount[@]}" --entrypoint python3 "$VLLM_IMAGE" \
      benchmarks/cache_tiers.py restart "${extra[@]}" || return 1
  else
    echo "no verified instance-store mount" > "$OUT/nvme.txt"
  fi
}
failed=0
for mode in bf16 fp8 off tiers old-off old-native lmcache; do
  if [[ "$job" != all && "$job" != "$mode" ]]; then continue; fi
  echo "Starting $mode"
  if [[ "$mode" == old-off && "$job" == all ]]; then
    preflight old "$CACHE_IMAGE"
    preload_weights old
  fi
  if [[ "$mode" == tiers ]]; then
    run_tiers || { echo "Failed $mode"; failed=1; }
  elif [[ "$mode" == fp8 ]] && ! probe_fp8 > "$OUT/fp8-check.log" 2>&1; then
    echo "FP8 capability check failed"
    failed=1
  else
    run_server "$mode" || { echo "Failed $mode"; failed=1; }
    stop_engine
  fi
  snapshot
done
exit "$failed"
