#!/usr/bin/env bash
set -euo pipefail
source serving/models.env
source scripts/gpu-host-functions.sh
root=/var/lib/inference-gateway
weights=$root/models/generation
cache=$root/split-cache
name=split-${RUN_ID,,}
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
if ! docker run --rm --entrypoint python3 "$image" -c 'import nixl'; then
  # Use the vLLM 0.35.0 connector requirement when absent in the base image.
  printf 'FROM %s\nUSER root\nRUN uv pip install --system nixl==1.5.2\n' "$image" |
    docker build -t inference-nixl:phase14 -
  image=inference-nixl:phase14
fi
docker run --rm --gpus all --entrypoint python3 "$image" -c '
import importlib.metadata as m
import torch, vllm, nixl
print(vllm.__version__, torch.__version__, torch.version.cuda, m.version("nixl"))
assert vllm.__version__ == "0.35.0" and torch.cuda.is_available()' > "$OUT/version.txt"
stop_engine() {
  if docker inspect "$name" >/dev/null 2>&1; then
    docker stop --time 20 "$name" >/dev/null || docker kill "$name" >/dev/null
    docker logs "$name" > "$OUT/$cell/engine.log" 2>&1
    if [[ "$cell" == long-* && "$ROLE" == trial ]]; then
      docker inspect --format '{{.State.Status}}' "$name" > "$OUT/$cell/stopped.txt"
      grep -Fxq exited "$OUT/$cell/stopped.txt"
    fi
    docker rm -f "$name" >/dev/null
  fi
}
cleanup() {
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
  flags=()
  client_env=()
  mounts=()
  budget=2048
  client=benchmarks/split_trial.py
  context=18432
  block=16
  if [[ "$arm" == split || "$arm" == fp8 ]]; then
    role=kv_producer
    [[ "$ROLE" != peer ]] || role=kv_consumer
    flags+=(--kv-transfer-config "{\"kv_connector\":\"NixlConnector\",\"kv_role\":\"$role\",\"kv_load_failure_policy\":\"fail\",\"kv_connector_extra_config\":{\"kv_lease_duration\":180}}")
    if [[ "$arm" == fp8 ]]; then flags+=(--kv-cache-dtype fp8); fi
  elif [[ "$arm" == tuned ]]; then
    budget=512
    flags+=(--scheduling-policy priority)
  elif [[ "$arm" == below || "$arm" == at || "$arm" == above || "$arm" == public ]]; then
    client=benchmarks/replication_trial.py
    context=8448
    block=64
    case "$arm" in
      below) slots=24 ;;
      at) slots=16 ;;
      above) slots=12 ;;
      public) slots=32; context=16640 ;;
    esac
    flags+=(--kv-cache-memory-bytes "$(((slots * 1024 + 2 * block) * 147456))"
      --enable-logging-iteration-details)
    # Every paired reset closes a measurement interval. Only observe actual
    # hash removals. No reference holding or transfer connector is enabled.
    pool=$(docker run --rm --entrypoint python3 "$image" -c '
from importlib.util import find_spec
from pathlib import Path
print(Path(find_spec("vllm").origin).parent / "v1/core/block_pool.py")')
    docker run --rm --entrypoint cat "$image" "$pool" > "$OUT/$cell/block_pool.txt"
    cp "$OUT/$cell/block_pool.txt" "$PWD/observe.py"
    printf '\nimport runpy, pathlib\nrunpy.run_path("/bench/benchmarks/residency_pool.py")["install"](BlockPool, pathlib.Path("/out/%s"))\n' "$cell" >> "$PWD/observe.py"
    mounts+=(-v "$PWD/observe.py:$pool:ro")
    printf '{"protect":false,"length":0}\n' > "$OUT/$cell/target.json"
    chown "$(docker run --rm --entrypoint id "$image" -u)" "$OUT/$cell"
  elif [[ "$arm" == overhead || "$arm" == arrivals ]]; then
    client=benchmarks/overhead_trial.py
    if [[ "$arm" == arrivals ]]; then client=benchmarks/validation_arrivals.py; fi
    client_env=(-e PYTHONPATH=/bench/src)
    context=8448
    flags+=(--kv-cache-memory-bytes "$(((67584 + 32) * 147456))" --enable-logging-iteration-details)
  elif [[ "$arm" == equal || "$arm" == ranked || "$arm" == tiered || "$arm" == ranktier ]]; then
    client=benchmarks/tier_trial.py
    context=8448
    if [[ "$arm" == tiered || "$arm" == ranktier ]]; then
      budget=512
      if [[ "$ROLE" == peer ]]; then budget=4096; fi
    fi
    if [[ "$arm" == ranked || "$arm" == ranktier ]]; then flags+=(--scheduling-policy priority); fi
    flags+=(--kv-cache-memory-bytes "$(((67584 + 32) * 147456))" --enable-logging-iteration-details)
  elif [[ "$arm" == short || "$arm" == long ]]; then
    client=benchmarks/failover_trial.py
    context=8448
    block=64
    flags+=(--kv-cache-memory-bytes "$(((16 * 1024 + 2 * block) * 147456))"
      --kv-cache-metrics --kv-cache-metrics-sample 1 --enable-logging-iteration-details)
  elif [[ "$arm" == probe || "$arm" == tight || "$arm" == spare ]]; then
    client=benchmarks/route_trial.py
    context=8448
    block=64
    slots=16
    if [[ "$arm" == spare ]]; then slots=17; fi
    flags+=(--kv-cache-memory-bytes "$(((slots * 1024 + 2 * block) * 147456))"
      --kv-cache-metrics --kv-cache-metrics-sample 1 --enable-logging-iteration-details)
  fi
  docker run -d --name "$name" --network host --gpus all --shm-size 3g --ulimit memlock=-1 \
    -e UCX_TLS=tcp,cuda_copy,self -e UCX_NET_DEVICES=all -e VLLM_NIXL_SIDE_CHANNEL_HOST="$host" \
    -e VLLM_NIXL_SIDE_CHANNEL_PORT=5600 -e VLLM_HOST_IP="$host" -e VLLM_SERVER_DEV_MODE=1 \
    -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -v "$weights:/model:ro" -v "$cache:/root/.cache" \
    -v "$PWD:/bench:ro" -v "$OUT:/out" "${mounts[@]}" -w /bench "$image" /model --served-model-name qwen \
    --host "$host" --port 8001 --dtype bfloat16 --enforce-eager --gpu-memory-utilization 0.85 \
    --max-model-len "$context" --max-num-seqs 8 --max-num-batched-tokens "$budget" --block-size "$block" \
    --enable-chunked-prefill --enable-prefix-caching --enable-prompt-tokens-details \
    "${flags[@]}" >/dev/null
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
    docker exec --user 0 "${client_env[@]}" "$name" python3 -u "$client" "$TRIAL" "$PEER" "$cell" "/out/$cell"
    if [[ "$arm" == long ]]; then
      # The original driver exits after drain. Continue from a CPU-only container
      # on the same client host after verifying that the primary engine exited.
      stop_engine
      docker run --rm --network host --user 0 --entrypoint python3 \
        -v "$weights:/model:ro" -v "$PWD:/bench:ro" -v "$OUT:/out" -w /bench \
        "$image" -u "$client" "$TRIAL" "$PEER" "$cell" "/out/$cell" terminated
    fi
    signal_peer done
  fi
  stop_engine
  aws s3 sync "$OUT/$cell" "$PAIR_URI/$ROLE/$cell" --only-show-errors
  echo "$(date -u +%FT%TZ) $cell complete"
  aws s3 cp "$OUT/host.log" "$PAIR_URI/progress-$ROLE" --only-show-errors
done
