#!/usr/bin/env bash
set -euo pipefail
: "${RUN_ID:?}" "${OUT:?}" "${ARTIFACT_URI:?}"
source serving/models.env
rep=$1
section=$2
offsets=(5 15 30)
offset=${offsets[rep]}
models=/var/lib/inference-gateway/models
weights=$models/generation
name="validation-${RUN_ID,,}"
image=inference-phase8-decider
mounts=(-v "$models:/models:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench)
opts=(--gpus all --shm-size 3g -e HF_HUB_OFFLINE=1 -e OPENBLAS_NUM_THREADS=1
      -e TOKENIZERS_PARALLELISM=false -e DEC_REV="$DEC_REV")
tag=setup
stop_engine() {
  if docker inspect "$name" >/dev/null 2>&1; then
    docker stop --time 20 "$name" >/dev/null
    docker logs "$name" > "$OUT/$tag-engine.log" 2>&1
    docker rm "$name" >/dev/null
  fi
}
cleanup() {
  kill "$sampler" 2>/dev/null || true
  wait "$sampler" || true
  stop_engine || docker rm -f "$name" >/dev/null
}
stamp() { python3 -c 'import time; print(time.monotonic_ns() // 1000000)'; }
mark() { printf '%s %d\n' "$1" "$(stamp)" >> "$OUT/clock.txt"; }
ready() {
  for ((i=0;i<300;i++)); do
    if [[ "$tag" == generation ]]; then
      curl --max-time 2 -fsS http://127.0.0.1:8001/health >/dev/null 2>&1 && return 0
    else
      docker exec "$name" python3 -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).read().decode())' > "$OUT/$tag-health.json" 2>/dev/null && return 0
    fi
    [[ "$(docker inspect -f '{{.State.Running}}' "$name")" == true ]] || break
    sleep 1
  done
  docker logs "$name" --tail 20 >&2
  return 1
}
decider() {
  tag=$1
  docker run -d --name "$name" "${opts[@]}" "${mounts[@]}" --entrypoint python3 \
    "$image" serving/state/server.py --policy fifo >/dev/null
  ready
}
printf '{"rep":%d,"offset_ms":%d,"section":"%s"}\n' "$rep" "$offset" "$section" > "$OUT/design.json"
cp serving/models.env "$OUT/"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
grep -q 'NVIDIA L4' "$OUT/gpu.txt"
TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
trap cleanup EXIT
mark prepare
if ! docker image inspect "$image" >/dev/null 2>&1 || [[ "$(cat "$models/decision/.phase8-revision" 2>/dev/null || true)" != "$DEC_REV" ]]; then
  bash scripts/phase8-prepare.sh
fi
mark decider_staged
if [[ "$section" != service ]]; then
  docker run --rm --name "$name" "${opts[@]}" "${mounts[@]}" -e PYTHONPATH=/bench/serving/state \
    --entrypoint python3 "$image" benchmarks/tail_trial.py /out --offset "$offset"
  aws s3 cp "$OUT/tail.jsonl" "$ARTIFACT_URI/tail.jsonl" --only-show-errors
fi
if [[ "$section" == tail ]]; then exit 0; fi
mark stage_generation
mkdir -p "$weights"
docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker pull "$VLLM_IMAGE"
if [[ $(cat "$weights/.revision" 2>/dev/null || true) != "$GEN_REV" ]]; then
  docker run --rm --user 0 --entrypoint hf -v "$weights:/weights" "$VLLM_IMAGE" download \
    "$GEN_MODEL" --revision "$GEN_REV" --local-dir /weights
  echo "$GEN_REV" > "$weights/.revision"
fi
sha256sum "$weights/tokenizer.json" "$weights/config.json" > "$OUT/model.sha256"
mark staged
decider initial
mark to_generation
stop_engine
tag=generation
docker run -d --name "$name" --network host "${opts[@]}" "${mounts[@]}" \
  -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1 "$VLLM_IMAGE" /models/generation \
  --served-model-name qwen --host 127.0.0.1 --port 8001 --dtype bfloat16 --enforce-eager \
  --gpu-memory-utilization 0.85 --max-model-len 18432 --max-num-seqs 8 --block-size 16 \
  --max-num-batched-tokens 2048 --enable-chunked-prefill --enable-prefix-caching \
  --enable-prompt-tokens-details --enable-logging-iteration-details >/dev/null
ready
mark generation_ready
curl -fsS 'http://127.0.0.1:8001/server_info?config_format=json' > "$OUT/config.json"
docker exec --user 0 "$name" python3 -u benchmarks/validation_service.py "$rep" /out
mark to_decider
stop_engine
decider returned
mark decider_ready
