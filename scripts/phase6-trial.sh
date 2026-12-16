#!/usr/bin/env bash
set -euo pipefail
: "${OUT:?}" "${RUN_ID:?}" "${ARTIFACT_URI:?}"
source serving/models.env
source scripts/gpu-host-functions.sh
export LAB_MODELS=/var/lib/inference-gateway/models
mkdir -p "$LAB_MODELS" "$OUT"
hybrid=$(jq -er .hybrid_model experiments/knowledge.json)
hybrid_rev=$(jq -er .hybrid_revision experiments/knowledge.json)
name="knowledge-${RUN_ID,,}"
cache=/var/lib/inference-gateway/phase6-compiler-cache
mkdir -p "$cache"
snapshot() { aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors; }
cleanup() {
  docker logs "$name" > "$OUT/${mode:-unknown}-engine.log" 2>&1 || true
  docker rm -f "$name" >/dev/null 2>&1 || true
  if [[ -n "${sampler:-}" ]]; then kill "$sampler" || true; fi
}
trap cleanup EXIT
systemctl start docker
docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker pull "$VLLM_IMAGE"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/gpu.csv" &
sampler=$!
docker run --rm --entrypoint python3 "$VLLM_IMAGE" -c 'import torch,transformers,vllm; print(torch.__version__,torch.version.cuda,transformers.__version__,vllm.__version__)' > "$OUT/runtime.txt"
failed=0
for mode in hybrid generation; do
  revision=$GEN_REV
  model=$GEN_MODEL
  extra=()
  if [[ "$mode" == hybrid ]]; then
    revision=$hybrid_rev
    model=$hybrid
    extra+=(--language-model-only)
  fi
  weights="$LAB_MODELS/$mode"
  mkdir -p "$weights"
  docker run --rm --entrypoint hf -v "$weights:/weights" "$VLLM_IMAGE" download \
    "$model" --revision "$revision" --local-dir /weights
  test -s "$weights/config.json" && test -s "$weights/tokenizer.json"
  cat "$weights"/*.safetensors > /dev/null
  cp "$weights/config.json" "$OUT/$mode-config.json"
  sha256sum "$weights/tokenizer.json" > "$OUT/$mode-tokenizer.sha256"
  mounts=(-v "$LAB_MODELS:/models:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -v "$cache:/root/.cache" -w /bench)
  engine=(--served-model-name qwen --dtype bfloat16 --enforce-eager --gpu-memory-utilization 0.85
          --max-model-len 18432 --max-num-seqs 8 --max-num-batched-tokens 2048 --enable-chunked-prefill
          --enable-prefix-caching --enable-prompt-tokens-details)
  docker run -d --name "$name" --gpus all --shm-size 3g \
    -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1 \
    -e INFERENCE_LAB_GENERATION_URL=http://127.0.0.1:8000 \
    -p 127.0.0.1:8001:8000 "${mounts[@]}" "$VLLM_IMAGE" "/models/$mode" \
    "${engine[@]}" "${extra[@]}" >/dev/null
  if wait_engine "$name" && docker exec "$name" python3 benchmarks/knowledge_native.py "$mode" "$revision" /out; then
    echo "Completed $mode native."
  else
    failed=1
  fi
  docker logs "$name" > "$OUT/$mode-engine.log" 2>&1
  docker rm -f "$name" >/dev/null
  snapshot
  if docker run --rm --gpus all --shm-size 3g --ulimit memlock=-1 -e HF_HUB_OFFLINE=1 \
     "${mounts[@]}" --entrypoint python3 "$VLLM_IMAGE" benchmarks/knowledge_restore.py "$mode" "$revision" /out; then
    echo "Completed $mode state probe."
  else
    failed=1
  fi
  snapshot
done
trap - EXIT
kill "$sampler"
wait "$sampler" || true
exit "$failed"
