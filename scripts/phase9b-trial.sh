#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
source serving/candidate.env
source scripts/gpu-host-functions.sh
models=/var/lib/inference-gateway/models
upstream=/var/lib/inference-gateway/clm-source
systemctl start docker
mkdir -p "$models"/{clm-encoder,clm-heads}
if [[ ! -d "$upstream/.git" ]]; then git init -q "$upstream"; fi
git -C "$upstream" fetch -q --depth=1 https://github.com/Contrastive-LM/CLM.git "$CLM_CODE_REV"
git -C "$upstream" checkout -q --detach "$CLM_CODE_REV"
test "$(git -C "$upstream" rev-parse HEAD)" = "$CLM_CODE_REV"
docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker pull "$VLLM_IMAGE"
get_weights() {
    docker run --rm -v "$models:/models" --entrypoint hf "$VLLM_IMAGE" download "$@"
}
get_weights "$CLM_ENCODER" --revision "$CLM_ENCODER_REV" --local-dir /models/clm-encoder
get_weights "$CLM_HEADS" CLM_v0.1-8B.pt --revision "$CLM_HEADS_REV" --local-dir /models/clm-heads
echo "$CLM_HEAD_SHA  $models/clm-heads/CLM_v0.1-8B.pt" | sha256sum -c -
preload_weights candidate "$models/clm-encoder"
name="candidate-$RUN_ID"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
cleanup() {
    kill "$sampler" 2>/dev/null || true
    docker logs "$name" > "$OUT/engine.log" 2>&1 || true
    docker rm -f "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT
start_ms=$(date +%s%3N)
docker run -d --name "$name" --gpus all --shm-size 3g -p 127.0.0.1:8001:8000 \
    -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e OMP_NUM_THREADS=1 \
    -v "$models:/models:ro" -v "$upstream:/clm:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench \
    "$VLLM_IMAGE" /models/clm-encoder --served-model-name qwen3-8b --runner pooling --convert embed \
    --pooler-config '{"seq_pooling_type":"LAST"}' --dtype bfloat16 --enforce-eager \
    --no-enable-prefix-caching --max-model-len 8192 --max-num-seqs 32 \
    --gpu-memory-utilization 0.90 >/dev/null
wait_engine "$name"
if [[ "${1:-}" == trace ]]; then
  echo "$(( $(date +%s%3N) - start_ms ))" > "$OUT/trace-startup-ms.txt"
  docker exec -e PYTHONPATH=/clm/src "$name" python3 benchmarks/trace_trial.py clm /out
  exit 0
fi
docker exec -e PYTHONPATH=/clm/src "$name" python3 benchmarks/candidate_trial.py /out /models/clm-heads/CLM_v0.1-8B.pt
