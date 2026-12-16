#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
source scripts/gpu-host-functions.sh
mode=${1:?cache mode}
case "$mode" in
  on) flag=--enable-prefix-caching ;;
  off) flag=--no-enable-prefix-caching ;;
  *) exit 2 ;;
esac
export LAB_MODELS=/var/lib/inference-gateway/models
name="context-$RUN_ID"
weights="$LAB_MODELS/generation"
model=$GEN_MODEL
revision=$GEN_REV
extra=()
client=()
if [[ $# -gt 1 ]]; then
  client=(--phase9a "$2")
  case "$2" in
    qwen35)
      weights="$LAB_MODELS/hybrid"
      model=$(jq -er .hybrid_model experiments/knowledge.json)
      revision=$(jq -er .hybrid_revision experiments/knowledge.json)
      extra+=(--language-model-only)
      ;;
    qwen3) ;;
    *) exit 2 ;;
  esac
fi
mkdir -p "$weights"
systemctl start docker
docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker pull "$VLLM_IMAGE"
docker run --rm --entrypoint hf -v "$weights:/weights" "$VLLM_IMAGE" download \
  "$model" --revision "$revision" --local-dir /weights
preload_weights "context-$mode" "$weights"
if [[ ! -s "$LAB_MODELS/decision/tokenizer.json" ]]; then
  mkdir -p "$LAB_MODELS/decision"
  docker run --rm --entrypoint hf -v "$LAB_MODELS/decision:/weights" "$VLLM_IMAGE" download \
    "$DEC_MODEL" tokenizer.json --revision "$DEC_REV" --local-dir /weights
fi
test -s "$LAB_MODELS/decision/tokenizer.json"
opts=(-v "$LAB_MODELS:/models:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench)
cleanup() {
  if [[ -n "${sampler:-}" ]]; then kill "$sampler" 2>/dev/null || true; fi
  docker logs "$name" > "$OUT/engine.log" 2>&1 || true
  docker rm -f "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
start_ms=$(date +%s%3N)
docker run -d --name "$name" --gpus all --shm-size 3g -e HF_HUB_OFFLINE=1 \
  -e MODEL_REVISION="$revision" -e VLLM_SERVER_DEV_MODE=1 -e VLLM_NO_USAGE_STATS=1 -p 127.0.0.1:8001:8000 \
  "${opts[@]}" "$VLLM_IMAGE" "/models/${weights##*/}" --served-model-name qwen --dtype bfloat16 \
  --enforce-eager --gpu-memory-utilization 0.85 --max-model-len 32768 --max-num-seqs 16 \
  --max-num-batched-tokens 2048 --enable-chunked-prefill "$flag" --max-logprobs 64 \
  --enable-prompt-tokens-details "${extra[@]}" >/dev/null
wait_engine "$name"
if [[ "${3:-}" == trace ]]; then
  echo "$(( $(date +%s%3N) - start_ms ))" > "$OUT/trace-startup-ms.txt"
  docker exec "$name" python3 benchmarks/trace_trial.py "qwen35-$mode" /out
  exit 0
fi
docker exec "$name" python3 benchmarks/context_trial.py "$mode" /out "${client[@]}"
