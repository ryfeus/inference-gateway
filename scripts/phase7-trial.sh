#!/usr/bin/env bash
set -euo pipefail
: "${OUT:?}" "${RUN_ID:?}" "${ARTIFACT_URI:?}"
source serving/models.env
source scripts/gpu-host-functions.sh
models=/var/lib/inference-gateway/models
name="decision-${RUN_ID,,}"
arm=${1:-both}
trial_options=()
if [[ $arm == qwen-split ]]; then
  arm=qwen
  trial_options+=(--split)
fi
if ! docker image inspect inference-phase7-decider >/dev/null 2>&1 || [[ ! -s "$models/.phase7-ready" || ! -s "$models/decision/tokenizer.json" || ! -s "$models/generation/tokenizer.json" ]]; then
  bash scripts/phase7-prepare.sh
fi
mounts=(-v "$models:/models:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench)
common=(--gpus all --shm-size 3g -e HF_HUB_OFFLINE=1 -e TOKENIZERS_PARALLELISM=false -e OPENBLAS_NUM_THREADS=1)
snapshot() { aws s3 sync "$OUT" "$ARTIFACT_URI" --only-show-errors --exclude '*.tmp'; }
cleanup() {
  if [[ -n "${sampler:-}" ]]; then kill "$sampler" 2>/dev/null || true; fi
  if [[ -n "${mirror:-}" ]]; then kill "$mirror" 2>/dev/null || true; fi
  docker logs "$name" > "$OUT/${mode:-startup}-last.log" 2>&1 || true
  docker rm -f "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT
(while sleep 75; do snapshot; done) &
mirror=$!
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
for mode in decider qwen; do
  [[ "$mode" == "$arm" || "$arm" == both ]] || continue
  if [[ "$mode" == decider ]]; then
    image=inference-phase7-decider
    flags=(--queue-timeout 300)
    docker run --rm "${common[@]}" "${mounts[@]}" --entrypoint python3 "$image" benchmarks/decision_profile.py /out
    snapshot
  else
    image=$VLLM_IMAGE
    flags=(/models/generation --served-model-name qwen --dtype bfloat16 --enforce-eager
      --gpu-memory-utilization 0.85 --max-model-len 32768 --max-num-seqs 16 --max-num-batched-tokens 2048
      --enable-chunked-prefill --no-enable-prefix-caching --max-logprobs 64)
  fi
  TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/$mode-gpu.csv" &
  sampler=$!
  docker run -d --name "$name" "${common[@]}" -e VLLM_NO_USAGE_STATS=1 -p 127.0.0.1:8001:8000 \
    "${mounts[@]}" "$image" "${flags[@]}" > /dev/null
  wait_engine "$name"
  curl -fsS localhost:8001/health > "$OUT/$mode-health.txt"
  docker exec "$name" python3 benchmarks/decision_trial.py "$mode" /out "${trial_options[@]}"
  docker logs "$name" > "$OUT/$mode-engine.log" 2>&1
  docker rm -f "$name" >/dev/null
  kill "$sampler" && wait "$sampler" || true
  sampler=""
  snapshot
done
kill "$mirror" && wait "$mirror" || true
trap - EXIT
