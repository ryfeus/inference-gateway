#!/usr/bin/env bash
set -euo pipefail
: "${OUT:?}" "${RUN_ID:?}" "${ARTIFACT_URI:?}"
source serving/models.env
arm=${1:-all}
name="state-${RUN_ID,,}"
models=/var/lib/inference-gateway/models
image=inference-phase8-decider
if ! docker image inspect "$image" >/dev/null 2>&1 || [[ "$(cat "$models/decision/.phase8-revision" 2>/dev/null || true)" != "$DEC_REV" ]]; then
  bash scripts/phase8-prepare.sh
fi
mounts=(-v "$models:/models:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench)
opts=(--gpus all --shm-size 3g -e HF_HUB_OFFLINE=1 -e OPENBLAS_NUM_THREADS=1 -e TOKENIZERS_PARALLELISM=false -e DEC_REV="$DEC_REV")
snapshot() { aws s3 sync "$OUT" "$ARTIFACT_URI" --exclude '*.tmp' --only-show-errors; }
cleanup() {
  if [[ -n "${mirror:-}" ]]; then kill "$mirror" 2>/dev/null || true; fi
  if [[ -n "${sampler:-}" ]]; then kill "$sampler" 2>/dev/null || true; fi
  if docker inspect "$name" >/dev/null 2>&1; then
    docker logs "$name" > "$OUT/${tag:-startup}-engine.log" 2>&1 || true
    docker rm -f "$name" >/dev/null || true
  fi
}
trap cleanup EXIT
(while sleep 45; do snapshot; done) &
mirror=$!
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
start_server() {
  tag=$1
  shift
  docker run -d --name "$name" "${opts[@]}" "${mounts[@]}" --entrypoint python3 "$image" serving/state/server.py "$@" >/dev/null
  for ((i=0;i<240;i++)); do
    docker exec "$name" python3 -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).read().decode())' > "$OUT/$tag-health.json" 2>/dev/null && return 0
    [[ "$(docker inspect -f '{{.State.Running}}' "$name")" == true ]] || break
    sleep 2
  done
  docker logs "$name" --tail 20 >&2
  return 1
}
finish_server() {
  docker logs "$name" > "$OUT/$tag-engine.log" 2>&1
  docker rm -f "$name" >/dev/null
  snapshot
}
suite() { docker exec "$name" python3 benchmarks/state_trial.py "$1" /out; }
if [[ "$arm" == dispatch || "$arm" == tail ]]; then
  docker run --rm --name "$name" "${opts[@]}" "${mounts[@]}" -e PYTHONPATH=/bench/serving/state \
    --entrypoint python3 "$image" "benchmarks/${arm}_trial.py" /out
  exit 0
fi
if [[ "$arm" == trace ]]; then
  start_ms=$(date +%s%3N)
  start_server trace --policy fifo
  echo "$(( $(date +%s%3N) - start_ms ))" > "$OUT/trace-startup-ms.txt"
  docker exec "$name" python3 benchmarks/trace_trial.py decider /out
  finish_server
  exit 0
fi
if [[ "$arm" == context || "$arm" == decision-baseline ]]; then
  start_server context --policy fifo
  if [[ "$arm" == decision-baseline ]]; then
    docker exec "$name" python3 benchmarks/decider_controls.py /out
  fi
  docker exec "$name" python3 benchmarks/context_trial.py decider /out
  finish_server
  exit 0
fi
if [[ "$arm" == all || "$arm" == mutation ]]; then
  docker run --rm "${opts[@]}" "${mounts[@]}" --entrypoint python3 "$image" serving/state/mutation_probe.py /out/kv-mutations.json
fi
if [[ "$arm" == all || "$arm" == primary || "$arm" == policies ]]; then
  start_server fifo --policy fifo
  if [[ "$arm" != policies ]]; then suite primary; fi
  if [[ "$arm" != primary ]]; then suite policy; fi
  finish_server
fi
if [[ "$arm" == all || "$arm" == policies ]]; then
  start_server cache-aware --policy cache-aware
  suite policy
  finish_server
fi
if [[ "$arm" == all || "$arm" == lifecycle ]]; then
  start_server lifecycle --slots 2 --ttl 1.5 --max-mib 384
  suite lifecycle
  finish_server
fi
