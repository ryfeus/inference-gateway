#!/usr/bin/env bash
set -euo pipefail
: "${OUT:?}" "${RUN_ID:?}" "${ARTIFACT_URI:?}"
export LAB_MODELS=${LAB_MODELS:-/var/lib/inference-gateway/models}
export PATH="/var/lib/inference-gateway/venv/bin:$PATH"
set -a
source serving/models.env
set +a
source scripts/gpu-host-functions.sh
name="phase3-${RUN_ID,,}"
baseline=(docker compose -p "$name" -f serving/compose.yaml)
container=
gpu_pid=
stop_engine() {
  if [[ -n "$container" ]]; then
    docker logs "$container" > "$OUT/$case_name-engine.log" 2>&1 || true
    docker rm -f "$container" >/dev/null
    container=
  fi
}
cleanup() {
  set +e
  stop_engine
  "${baseline[@]}" --profile generation down
  if [[ -n "$gpu_pid" ]]; then kill "$gpu_pid"; fi
}
trap cleanup EXIT
config=experiments/prefill-contention.json
cp "$config" serving/models.env "$OUT/"
nvidia-smi -q > "$OUT/nvidia-smi.txt"
TZ=UTC nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used,memory.total --format=csv,nounits -l 1 > "$OUT/gpu.csv" &
gpu_pid=$!
bash scripts/prepare-host.sh generation
preload_weights phase3
"${baseline[@]}" up -d generation
wait_engine "$("${baseline[@]}" ps -q generation)"
python benchmarks/prefill_contention.py calibration "$OUT"
"${baseline[@]}" --profile generation down
mkdir -p "$PWD/compiler-cache"
context=$(jq -r .max_model_len "$config")
failed=0
while read -r budget slots chunked; do
  flag=--enable-chunked-prefill
  mode=chunked
  if [[ "$chunked" == false ]]; then flag=--no-enable-chunked-prefill; mode=unchunked; fi
  case_name="$mode-b$budget-s$slots"
  echo "Starting $case_name"
  container=$(docker run -d --name "$name-$case_name" --gpus all --shm-size 3g \
    -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1 \
    -p 127.0.0.1:8001:8000 -v "$LAB_MODELS:/models:ro" -v "$PWD/compiler-cache:/root/.cache" \
    "$VLLM_IMAGE" /models/generation --served-model-name qwen --dtype bfloat16 --enforce-eager \
    --no-enable-prefix-caching --gpu-memory-utilization 0.85 --max-model-len "$context" \
    --max-num-seqs "$slots" --max-num-batched-tokens "$budget" "$flag")
  if wait_engine "$container" && python benchmarks/prefill_contention.py "$case_name" "$OUT"; then
    echo "Completed $case_name"
  else failed=1; fi
  stop_engine
  aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors
done < <(jq -r '.engines[] | [.budget,.slots,.chunked] | @tsv' "$config")
python benchmarks/prefill_report.py "$OUT" || failed=1
exit "$failed"
