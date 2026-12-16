#!/usr/bin/env bash
set -euo pipefail
: "${OUT:?}" "${RUN_ID:?}" "${ARTIFACT_URI:?}"
export LAB_MODELS=${LAB_MODELS:-/var/lib/inference-gateway/models}
export PATH="/var/lib/inference-gateway/venv/bin:$PATH"
set -a
source serving/models.env
source serving/phase2.env
set +a
name="phase2-${RUN_ID,,}"
baseline=(docker compose -p "$name" -f serving/compose.yaml)
gpu_pid=
container=
stop_container() {
  if [[ -n "$container" ]]; then
    docker logs "$container" > "$OUT/$mode-engine.log" 2>&1 || true
    docker rm -f "$container" >/dev/null
    container=
  fi
}
cleanup() {
  set +e
  stop_container
  "${baseline[@]}" --profile generation down
  if [[ -n "$gpu_pid" ]]; then kill "$gpu_pid"; fi
}
trap cleanup EXIT
source scripts/gpu-host-functions.sh
cp experiments/{baseline,prefix-cache}.json serving/{models,phase2}.env "$OUT/"
nvidia-smi -q > "$OUT/nvidia-smi.txt"
TZ=UTC nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used,memory.total --format=csv,nounits -l 1 > "$OUT/gpu.csv" &
gpu_pid=$!
bash scripts/prepare-host.sh generation
cp "$LAB_MODELS/generation/config.json" "$OUT/model-config.json"
preload_weights calibration
"${baseline[@]}" up -d generation
wait_engine "$("${baseline[@]}" ps -q generation)"
python benchmarks/prefix_cache.py calibration "$OUT"
"${baseline[@]}" --profile generation down
docker pull "$CACHE_IMAGE"
preload_weights comparison
docker run --rm --entrypoint python3 "$CACHE_IMAGE" -c 'import importlib.metadata as m, torch, sys; print(sys.version, torch.__version__, torch.version.cuda, m.version("vllm"), m.version("lmcache"))' > "$OUT/cache-runtime.txt"
config=experiments/prefix-cache.json
failed=0
for mode in off native lmcache; do
  container=$(docker run -d --name "$name-$mode" --gpus all --shm-size 3g \
    --ulimit memlock=-1 --ulimit stack=67108864 \
    -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1 \
    -p 127.0.0.1:8001:8000 -p 127.0.0.1:8003:8080 \
    -v "$LAB_MODELS:/models:ro" -v "$PWD/serving/phase2-engine.sh:/engine.sh:ro" \
    --entrypoint bash "$CACHE_IMAGE" /engine.sh "$mode" "$(jq -r .max_model_len "$config")" \
    "$(jq -r .host_cache_gb "$config")" "$(jq -r .chunk_size "$config")")
  if wait_engine "$container" && python benchmarks/prefix_cache.py "$mode" "$OUT"; then
    echo "Completed $mode"
  else failed=1; fi
  stop_container
  aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors
done
VLLM_IMAGE="$CACHE_IMAGE" python benchmarks/prefix_cache_report.py "$OUT" || failed=1
exit "$failed"
