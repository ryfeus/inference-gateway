#!/usr/bin/env bash
# One disposable L40S. All timing measurements and HTTP requests stay on this host.
set -euo pipefail
source serving/models.env
source serving/phase2.env
source scripts/gpu-host-functions.sh
: "${RUN_ID:?}" "${OUT:?}" "${ARTIFACT_URI:?}"
root=/var/lib/inference-gateway
weights=$root/models/generation
spec=experiments/scale.json
name=scale-${RUN_ID,,}
mkdir -p "$weights"
systemctl start docker
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader,nounits > "$OUT/gpu.txt"
awk -F, '$1=="NVIDIA L40S" && $3+0>=44000 {good++} END {exit !(NR==1 && good==1)}' "$OUT/gpu.txt"
df -B1 "$root" > "$OUT/storage.txt"
test "$(df -B1 --output=avail "$root" | tail -1)" -gt 95000000000
cp "$spec" serving/{models,phase2}.env "$OUT/"
progress() {
  echo "$(date -u +%FT%TZ) $*" | tee -a "$OUT/progress.txt"
  aws s3 cp "$OUT/progress.txt" "$ARTIFACT_URI/progress.txt" --only-show-errors
}
pull() { docker image inspect "$1" >/dev/null 2>&1 || docker pull "$1"; }
stop_engine() {
  if docker inspect "$name" >/dev/null 2>&1; then
    docker stop --time 25 "$name" >/dev/null || docker kill "$name" >/dev/null
    docker logs --timestamps "$name" > "$directory/engine.log" 2>&1
    docker rm -f "$name" >/dev/null
  fi
}
cleanup() {
  set +e
  kill "$sampler" 2>/dev/null
  wait "$sampler" 2>/dev/null
  stop_engine
}
TZ=UTC nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,noheader,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
trap cleanup EXIT
progress "verified L40S, preparing model"
pull "$VLLM_IMAGE"
model=$(jq -er .model "$spec")
revision=$(jq -er .revision "$spec")
if [[ $(cat "$weights/.revision" 2>/dev/null || true) != "$revision" ]]; then
  docker run --rm --user 0 --entrypoint hf -v "$weights:/weights" "$VLLM_IMAGE" download \
    "$model" --revision "$revision" --local-dir /weights
fi
jq -r '.sha256 | to_entries[] | "\(.value)  \(.key)"' "$spec" > "$OUT/model.sha256"
(cd "$weights" && sha256sum -c "$OUT/model.sha256")
test "$(find "$weights" -maxdepth 1 -name '*.safetensors' | wc -l)" -eq 4
echo "$revision" > "$weights/.revision"
cp "$weights/config.json" "$OUT/model-config.json"
docker run --rm --entrypoint python3 "$VLLM_IMAGE" -c '
import sys, importlib.metadata as m
print(sys.version, m.version("vllm"))
assert m.version("vllm").split("+")[0]=="0.35.0"' > "$OUT/runtime.txt"
invoke() {
  docker exec --user 0 "$name" python3 -u benchmarks/scale_trial.py "$@"
}
start_engine() {
  local image=$VLLM_IMAGE mode=off budget=2048 context=8448
  local flags=(--max-num-seqs 8 --block-size 16 --enable-logging-iteration-details)
  if [[ "$arm" != 16384 ]]; then
    flags+=(--kv-cache-memory-bytes "$(jq -er .allocation "$OUT/capacity.json")" --enable-chunked-prefill)
  fi
  case "$arm" in
    16384) budget=16384; flags+=(--no-enable-chunked-prefill) ;;
    512|2048) budget=$arm ;;
    ramp) mode=native; context=18432; flags+=(--kv-cache-metrics --kv-cache-metrics-sample 1) ;;
    off|native|lmcache)
      mode=$arm
      image=$CACHE_IMAGE
      context=$(jq -er .cache_context "$OUT/capacity.json")
      if [[ "$arm" == lmcache ]]; then mode=lmcache-fixed; fi ;;
    *) exit 2 ;;
  esac
  flags+=(--max-num-batched-tokens "$budget")
  preload_weights "$arm" "$weights"
  docker run -d --name "$name" --gpus all --shm-size 4g --ulimit memlock=-1 --ulimit stack=67108864 \
    -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1 \
    -e INFERENCE_LAB_GENERATION_URL=http://127.0.0.1:8000 -p 127.0.0.1:8001:8000 \
    -v "$root/models:/models:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench \
    --entrypoint bash "$image" serving/phase2-engine.sh "$mode" "$context" 8 256 "${flags[@]}" >/dev/null
  if ! wait_engine "$name"; then return 1; fi
  curl -fsS "http://127.0.0.1:8001/server_info?config_format=json" > "$directory/config.json"
}
for arm in 16384 512 2048 off native lmcache ramp; do
  directory="$OUT/$arm"
  mkdir "$directory"
  progress "$arm starting"
  if [[ "$arm" == off ]]; then
    pull "$CACHE_IMAGE"
    docker run --rm --entrypoint python3 "$CACHE_IMAGE" -c '
import sys, importlib.metadata as m
print(sys.version, m.version("vllm"), m.version("lmcache"))
assert m.version("vllm").split("+")[0]=="0.34.0" and m.version("lmcache").split("+")[0]=="0.5.9"' > "$OUT/cache-runtime.txt"
  fi
  if [[ "$arm" == lmcache ]]; then
    if ! start_engine || ! invoke lmcache; then
      echo "Incomplete host tier. Inspect diagnostics before any attribution." > "$directory/unsupported.txt"
    fi
  else
    start_engine
    if [[ "$arm" == ramp ]]; then
      for group in 0-unbounded 0-original 0-scaled 1-original 1-scaled 1-unbounded 2-scaled 2-unbounded 2-original; do
        progress "$group starting"
        stamp=$(date -u +%Y-%m-%dT%H:%M:%S.%NZ)
        invoke ramp "$group"
        docker logs --timestamps --since "$stamp" "$name" 2>&1 | \
          sed -nE 's/^([^ ]+) .*Iteration\(([0-9]+)\): [0-9]+ context requests, ([0-9]+) context tokens, [0-9]+ generation requests, ([0-9]+) generation tokens.*$/\1,\2,\3,\4/p' | \
          gzip -c > "$directory/$group/iterations.csv.gz"
        cp "$OUT/device.csv" "$directory/$group/gpu.csv"
        aws s3 sync "$directory/$group" "$ARTIFACT_URI/ramp/$group" --only-show-errors
        progress "$group complete"
      done
    else
      invoke "$arm"
    fi
  fi
  stop_engine
  aws s3 sync "$directory" "$ARTIFACT_URI/$arm" --only-show-errors
  if [[ "$arm" == 16384 ]]; then
    aws s3 cp "$OUT/capacity.json" "$ARTIFACT_URI/capacity.json" --only-show-errors
  fi
  progress "$arm closed"
done
