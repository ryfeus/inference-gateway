#!/usr/bin/env bash
# One local engine per worker. Only the trial process sees its loopback port.
set -euo pipefail
source serving/models.env
source serving/phase10.env
source scripts/gpu-host-functions.sh
root=/var/lib/inference-gateway
weights=$root/models/generation
name=contract-${RUN_ID,,}
engine=vllm
if [[ "$ROLE" == peer ]]; then engine=sglang; fi
[[ " $* " == *" $engine "* ]] || exit 0
echo "$(date -u +%FT%TZ) $engine setup"
systemctl start docker
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
grep -q 'NVIDIA L4' "$OUT/gpu.txt"
image=$VLLM_IMAGE
if [[ "$engine" == sglang ]]; then image=$SGLANG_IMAGE; fi
docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image"
if [[ $(cat "$weights/.revision" 2>/dev/null || true) != "$GEN_REV" ]]; then
  mkdir -p "$weights"
  docker run --rm --user 0 --entrypoint python3 -v "$weights:/weights" "$image" -c '
import sys
from huggingface_hub import snapshot_download
snapshot_download(repo_id=sys.argv[1],revision=sys.argv[2],local_dir="/weights")' "$GEN_MODEL" "$GEN_REV"
  echo "$GEN_REV" > "$weights/.revision"
fi
test "$(jq -er .build.GEN_REV results/2026-12-12-l4-disaggregation/provenance.json)" = "$GEN_REV"
cp serving/{phase10,models}.env "$OUT/"
sha256sum "$weights/tokenizer.json" "$weights/config.json" > "$OUT/model.sha256"
preload_weights generation "$weights"
cache=$root/contract-cache/$engine
mkdir -p "$cache" "$OUT/$engine"
engine_args=(--host 0.0.0.0 --port 8000 --served-model-name qwen --dtype bfloat16)
entry=()
if [[ "$engine" == vllm ]]; then
  flags=(/model --enforce-eager --gpu-memory-utilization 0.85 --max-model-len 8448
    --max-num-seqs 8 --max-num-batched-tokens 2048 --block-size 64 --enable-chunked-prefill
    --enable-prefix-caching --enable-prompt-tokens-details)
else
  entry=(--entrypoint python3)
  flags=(-m sglang.launch_server --model-path /model --attention-backend triton
    --disable-prefill-cuda-graph --disable-decode-cuda-graph --enable-metrics
    --incremental-streaming-output --context-length 8448 --max-running-requests 8
    --mem-fraction-static 0.86 --max-total-tokens 76800 --page-size 64 --chunked-prefill-size 2048
    --max-prefill-tokens 2048 --stream-interval 1)
  docker run --rm --gpus all --entrypoint python3 "$image" -m sglang.launch_server --help > "$OUT/help.txt"
  if grep -q -- '--enable-cache-report' "$OUT/help.txt"; then flags+=(--enable-cache-report); fi
fi
cleanup() {
  kill "$sampler" 2>/dev/null || true
  wait "$sampler" || true
  if docker inspect "$name" >/dev/null 2>&1; then
    docker stop --time 20 "$name" >/dev/null || docker kill "$name" >/dev/null
    docker logs "$name" > "$OUT/engine.log" 2>&1
    docker rm "$name" >/dev/null
  fi
}
TZ=UTC nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
trap cleanup EXIT
docker run -d --name "$name" --gpus all --shm-size 4g --ulimit memlock=-1 --ulimit stack=67108864 \
  -p 127.0.0.1:8001:8000 -e HF_HUB_OFFLINE=1 -e VLLM_SERVER_DEV_MODE=1 -e VLLM_NO_USAGE_STATS=1 \
  -v "$weights:/model:ro" -v "$cache:/root/.cache" -v "$PWD:/bench:ro" -v "$OUT/$engine:/out" -w /bench \
  "${entry[@]}" "$image" "${flags[@]}" "${engine_args[@]}" >/dev/null
wait_engine "$name"
chown "$(docker exec "$name" id -u)" "$OUT/$engine"
echo "$(date -u +%FT%TZ) $engine ready"
docker exec "$name" python3 -u benchmarks/contract_trial.py "$engine" /out
echo "$(date -u +%FT%TZ) $engine complete"
