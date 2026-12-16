#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
source scripts/gpu-host-functions.sh
root=/var/lib/inference-gateway
weights=$root/models/generation
cache=$root/split-cache
name=batch-${RUN_ID,,}
host=$TRIAL
[[ "$ROLE" != peer ]] || host=$PEER
mkdir -p "$weights" "$cache"
systemctl start docker
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv > "$OUT/gpu.txt"
grep -q 'NVIDIA L4' "$OUT/gpu.txt"
docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker pull "$VLLM_IMAGE"
if [[ $(cat "$weights/.revision" 2>/dev/null || true) != "$GEN_REV" ]]; then
  docker run --rm --user 0 --entrypoint hf -v "$weights:/weights" "$VLLM_IMAGE" download \
    "$GEN_MODEL" --revision "$GEN_REV" --local-dir /weights
  echo "$GEN_REV" > "$weights/.revision"
fi
cp serving/models.env "$OUT/"
sha256sum "$weights/tokenizer.json" "$weights/config.json" > "$OUT/model.sha256"
preload_weights generation "$weights"
image=$VLLM_IMAGE
docker run --rm --gpus all --entrypoint python3 "$image" -c '
import torch, vllm
print(vllm.__version__, torch.__version__, torch.version.cuda)
assert vllm.__version__ == "0.35.0" and torch.cuda.is_available()' > "$OUT/version.txt"
core=$(docker run --rm --entrypoint python3 "$image" -c '
from importlib.util import find_spec
from pathlib import Path
print(Path(find_spec("vllm").origin).parent / "v1/core")')
uid=$(docker run --rm --entrypoint id "$image" -u)
docker run --rm --entrypoint cat "$image" "$core/sched/scheduler.py" > "$OUT/scheduler.txt"
docker run --rm --entrypoint cat "$image" "$core/block_pool.py" > "$OUT/block_pool.txt"
watcher=
stop_engine() {
  if docker inspect "$name" >/dev/null 2>&1; then
    docker stop --time 20 "$name" >/dev/null || docker kill "$name" >/dev/null
    docker logs "$name" > "$OUT/$cell/engine.log" 2>&1
    docker rm -f "$name" >/dev/null
  fi
}
cleanup() {
  if [[ -n "$watcher" ]]; then kill "$watcher" 2>/dev/null || true; fi
  kill "$sampler" 2>/dev/null || true
  wait "$sampler" || true
  stop_engine
}
signal_peer() {
  printf '%s\n' "$cell" | aws s3 cp - "$PAIR_URI/signals/$cell-$1" --only-show-errors
}
await_signal() {
  for ((step=0;step<600;step++)); do
    if aws s3 cp "$PAIR_URI/signals/$cell-$1" - --only-show-errors 2>/dev/null | grep -Fxq "$cell"; then return 0; fi
    if aws s3 cp "$PAIR_URI/failed" - --only-show-errors 2>/dev/null; then return 1; fi
    sleep 3
  done
  return 1
}
TZ=UTC nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu --format=csv,nounits -l 1 > "$OUT/device.csv" &
sampler=$!
trap cleanup EXIT
for cell in "$@"; do
  echo "$(date -u +%FT%TZ) $cell launch"
  mkdir "$OUT/$cell"
  arm=${cell%-*}
  host=$TRIAL
  [[ "$ROLE" != peer ]] || host=$PEER
  context=8448
  slots=16
  cache_flag=--enable-prefix-caching
  printf '{"protect":false,"length":0}\n' > "$OUT/$cell/target.json"
  case "$arm" in
    native|off|hold|refresh)
      if [[ "$ROLE" == peer ]]; then
        signal_peer ready
        await_signal done
        continue
      fi
      host=127.0.0.1
      context=16640
      kv=4841275392
      if [[ "$arm" == off ]]; then cache_flag=--no-enable-prefix-caching; fi
      echo null > "$OUT/$cell/target.json" ;;
    tight|spare|refusals|failure)
      if [[ "$arm" == spare ]]; then slots=17; fi
      kv=$(((slots * 1024 + 128) * 147456)) ;;
    *) exit 2 ;;
  esac
  chown "$uid" "$OUT/$cell"
  cp "$OUT/scheduler.txt" "$PWD/scheduler.py"
  cp "$OUT/block_pool.txt" "$PWD/block_pool.py"
  printf '\nimport runpy, pathlib\nrunpy.run_path("/bench/benchmarks/batching_observer.py")["install"](Scheduler, pathlib.Path("/out/%s"))\n' "$cell" >> "$PWD/scheduler.py"
  printf '\nimport runpy, pathlib\nrunpy.run_path("/bench/benchmarks/residency_pool.py")["install"](BlockPool, pathlib.Path("/out/%s"))\n' "$cell" >> "$PWD/block_pool.py"
  docker run -d --name "$name" --network host --gpus all --shm-size 3g --ulimit memlock=-1 \
    -e VLLM_HOST_IP="$host" -e VLLM_SERVER_DEV_MODE=1 -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 \
    -v "$weights:/model:ro" -v "$cache:/root/.cache" -v "$PWD:/bench:ro" -v "$OUT:/out" \
    -v "$PWD/scheduler.py:$core/sched/scheduler.py:ro" -v "$PWD/block_pool.py:$core/block_pool.py:ro" \
    -w /bench "$image" /model --served-model-name qwen --host "$host" --port 8001 \
    --dtype bfloat16 --enforce-eager --gpu-memory-utilization 0.85 --max-model-len "$context" \
    --max-num-seqs 8 --max-num-batched-tokens 2048 --block-size 64 --enable-chunked-prefill \
    "$cache_flag" --enable-prompt-tokens-details --kv-cache-memory-bytes "$kv" \
    --kv-cache-metrics --kv-cache-metrics-sample 1 --enable-logging-iteration-details >/dev/null
  for ((i=0;i<240;i++)); do
    curl -fsS --max-time 3 "http://$host:8001/health" >/dev/null 2>&1 && break
    [[ "$(docker inspect -f '{{.State.Running}}' "$name")" == true ]] || exit 1
    sleep 3
  done
  ((i < 240))
  curl -fsS "http://$host:8001/server_info?config_format=json" > "$OUT/$cell/config.json"
  echo "$(date -u +%FT%TZ) $cell ready"
  if [[ "$ROLE" == peer ]]; then
    signal_peer ready
    await_signal done
  else
    await_signal ready
    if [[ "$arm" == failure ]]; then
      # Only this cell's disposable primary. Never retry the committed POST.
      (
        for ((tick=0;tick<18000;tick++)); do
          if [[ -s "$OUT/$cell/first-token" ]]; then
            docker kill "$name" >/dev/null
            docker inspect --format '{{.State.Status}} {{.State.ExitCode}}' "$name" > "$OUT/$cell/stopped.txt"
            grep -Fxq 'exited 137' "$OUT/$cell/stopped.txt"
            exit 0
          fi
          sleep 0.01
        done
        exit 1
      ) &
      watcher=$!
    fi
    docker run --rm --network host --user 0 --entrypoint python3 \
      -v "$weights:/model:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench \
      "$image" -u benchmarks/batching_trial.py "$TRIAL" "$PEER" "$cell" "/out/$cell"
    if [[ -n "$watcher" ]]; then wait "$watcher"; watcher=; fi
    signal_peer done
  fi
  stop_engine
  aws s3 sync "$OUT/$cell" "$PAIR_URI/$ROLE/$cell" --only-show-errors
  echo "$(date -u +%FT%TZ) $cell complete"
  aws s3 cp "$OUT/host.log" "$PAIR_URI/progress-$ROLE" --only-show-errors
done
