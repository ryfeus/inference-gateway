#!/usr/bin/env bash
set -euo pipefail
: "${OUT:?}" "${ARTIFACT_URI:?}"
export LAB_MODELS=${LAB_MODELS:-/var/lib/inference-gateway/models}
export PATH="/var/lib/inference-gateway/venv/bin:$PATH"
set -a
source serving/models.env
set +a
dc=(docker compose -f serving/compose.yaml)
gateway_pid= gpu_pid=
cleanup() {
  set +e
  "${dc[@]}" --profile generation --profile decision logs --no-color >> "$OUT/engines.log" 2>&1
  "${dc[@]}" --profile generation --profile decision down
  [[ -z "$gateway_pid" ]] || kill "$gateway_pid"
  [[ -z "$gpu_pid" ]] || kill "$gpu_pid"
  aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors
}
trap cleanup EXIT
cp serving/models.env experiments/baseline.json "$OUT/"
nvidia-smi -q > "$OUT/nvidia-smi.txt"
lsblk -o NAME,TYPE,SIZE,MODEL,FSTYPE,MOUNTPOINT > "$OUT/storage.txt"
"${dc[@]}" --profile generation --profile decision config > "$OUT/compose.yaml"
TZ=UTC nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used,memory.total --format=csv,nounits -l 1 > "$OUT/gpu.csv" &
gpu_pid=$!
wait_service() {
  local service=$1 port=$2 container
  for ((i=0;i<180;i++)); do
    curl -fsS --max-time 3 "http://127.0.0.1:$port/health" >/dev/null 2>&1 && return 0
    container=$("${dc[@]}" ps -a -q "$service")
    if [[ -n "$container" && "$(docker inspect -f '{{.State.Running}}' "$container")" == false ]]; then break; fi
    sleep 5
  done
  "${dc[@]}" logs "$service" >&2
  return 1
}
stop_engine() {
  "${dc[@]}" logs --no-color "$1" >> "$OUT/engines.log"
  "${dc[@]}" rm -sf "$1"
}
start_gen() {
  MODEL_DIR="$1" "${dc[@]}" up --force-recreate -d generation || return 1
  wait_service generation 8001
}
failed=0
gen_ready=0
if bash scripts/prepare-host.sh generation; then
  gen_ready=1
  docker run --rm --gpus all --entrypoint nvidia-smi "$VLLM_IMAGE" -L > "$OUT/container-gpu.txt"
  docker image inspect "$VLLM_IMAGE" --format '{{.Id}} {{json .RepoDigests}}' > "$OUT/images.txt"
  if start_gen smoke && python benchmarks/trial.py smoke "$OUT"; then echo 'Qwen smoke passed'; else failed=1; fi
  stop_engine generation
  if start_gen generation && python benchmarks/trial.py matrix "$OUT"; then echo 'Generative baseline passed'; else failed=1; fi
  stop_engine generation
else failed=1; fi
dec_ready=0
if bash scripts/prepare-host.sh decision && "${dc[@]}" up -d decision && wait_service decision 8002; then
  docker image inspect inference-gateway-lab-decision --format '{{.Id}}' >> "$OUT/images.txt"
  curl -fsS localhost:8002/health > "$OUT/decision-health.json"
  if python benchmarks/trial.py decision-smoke "$OUT"; then dec_ready=1; else failed=1; fi
else failed=1; fi
uvicorn inference_lab.main:app --host 127.0.0.1 --port 8080 > "$OUT/gateway.log" 2>&1 &
gateway_pid=$!
for ((i=0;i<30;i++)); do curl -fsS localhost:8080/openapi.json >/dev/null 2>&1 && break; sleep 1; done
if [[ "$dec_ready" = 1 ]]; then python benchmarks/trial.py decision "$OUT" || failed=1; fi
stop_engine decision
if [[ "$gen_ready" = 1 ]] && start_gen generation; then
  python benchmarks/trial.py generation "$OUT" || failed=1
else failed=1; fi
stop_engine generation
python benchmarks/report.py "$OUT"
exit "$failed"
