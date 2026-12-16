#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
source scripts/gpu-host-functions.sh
root=/var/lib/inference-gateway
models="$root/models"
export UV_PROJECT_ENVIRONMENT="$root/venv"
if [[ ! -x "$root/tools/bin/uv" ]]; then
  python3 -m pip --version || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y python3-pip; }
  python3 -m pip install --target "$root/tools" uv==0.11.21
fi
"$root/tools/bin/uv" sync --frozen --no-dev --python 3.12
bash scripts/phase8-prepare.sh
export PATH="$UV_PROJECT_ENVIRONMENT/bin:$PATH" PYTHONPATH="$PWD/src"
export GENERATION_MODEL="$GEN_MODEL@$GEN_REV" DECISION_MODEL="$DEC_MODEL@$DEC_REV"
name="gateway-$RUN_ID"
engine=native
stop_engine() {
  docker logs "$name" > "$OUT/$engine.log" 2>&1 || true
  docker rm -f "$name" >/dev/null
}
cleanup() {
  # The SSM wrapper hashes the output directory as soon as this shell exits.
  # Reap both writers so their final log lines are included in that snapshot.
  kill "$gateway" 2>/dev/null || true
  if [[ -n "${sampler:-}" ]]; then
    kill "$sampler" 2>/dev/null || true
    wait "$sampler" || true
  fi
  wait "$gateway" || true
  if docker inspect "$name" >/dev/null 2>&1; then stop_engine; fi
}
uvicorn inference_lab.main:app --host 127.0.0.1 --port 8080 --no-access-log > "$OUT/gateway.log" 2>&1 &
gateway=$!
trap cleanup EXIT
TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
run=(docker run -d --name "$name" --gpus all --shm-size 3g -v "$models:/models:ro" -e HF_HUB_OFFLINE=1)
for engine in native state chat; do
  echo "Starting $engine"
  case "$engine" in
    native)
      "${run[@]}" -p 127.0.0.1:8002:8000 inference-phase8-decider --queue-timeout 300 >/dev/null
      port=8002 ;;
    state)
      "${run[@]}" --network host -v "$PWD:/bench:ro" -w /bench -e DEC_REV="$DEC_REV" \
        --entrypoint python3 inference-phase8-decider serving/state/server.py \
        --policy cache-aware --slots 32 --max-queue 12 --reserve 3 --work-ms 650 >/dev/null
      port=8000 ;;
    chat)
      mkdir -p "$models/generation"
      docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker pull "$VLLM_IMAGE"
      docker run --rm --entrypoint hf -v "$models/generation:/weights" "$VLLM_IMAGE" download \
        "$GEN_MODEL" --revision "$GEN_REV" --local-dir /weights
      preload_weights generation "$models/generation"
      "${run[@]}" -p 127.0.0.1:8001:8000 -e VLLM_NO_USAGE_STATS=1 "$VLLM_IMAGE" \
        /models/generation --served-model-name qwen --dtype bfloat16 --enforce-eager \
        --gpu-memory-utilization 0.85 --max-model-len 4096 --max-num-seqs 16 \
        --no-enable-prefix-caching >/dev/null
      port=8001 ;;
  esac
  for ((i=0; i<240; i++)); do
    curl -fsS --max-time 3 "http://127.0.0.1:$port/health" > "$OUT/$engine-health.txt" 2>/dev/null && break
    [[ "$(docker inspect -f '{{.State.Running}}' "$name")" == true ]] || exit 1
    sleep 3
  done
  (( i < 240 ))
  python benchmarks/gateway_trial.py "$engine" "$OUT"
  stop_engine
  aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors
done
