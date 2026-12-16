#!/usr/bin/env bash
set -euo pipefail
mode=$1
max_len=$2
params=(--served-model-name qwen --dtype bfloat16 --enforce-eager
        --gpu-memory-utilization 0.85 --max-model-len "$max_len"
        --enable-prompt-tokens-details --host 0.0.0.0 --port 8000)
case "$mode" in
  off) params+=(--no-enable-prefix-caching) ;;
  native) params+=(--enable-prefix-caching) ;;
  lmcache|lmcache-fixed)
    # Default VMM transport requires dynamic cache sizing in the pinned MP build.
    # Phase 17A holds the GPU byte budget constant across every arm.
    ipc=''
    if [[ "$mode" == lmcache-fixed ]]; then ipc=',"lmcache.mp.use_vmm_api":false'; fi
    lmcache server --host 127.0.0.1 --port 5555 --http-host 0.0.0.0 --http-port 8080 \
      --l1-size-gb "$3" --eviction-policy LRU --chunk-size "$4" &
    server=$!
    ready=0
    for ((i=0; i<180; i++)); do
      kill -0 "$server"
      if python3 -c 'import urllib.request; urllib.request.urlopen("http://localhost:8080/healthcheck", timeout=2)' 2>/dev/null; then ready=1; break; fi
      sleep 1
    done
    [[ "$ready" == 1 ]] || { echo "LMCache readiness timed out" >&2; exit 1; }
    params+=(--enable-prefix-caching --kv-transfer-config
      '{"kv_connector":"LMCacheMPConnector","kv_connector_module_path":"lmcache.integration.vllm.lmcache_mp_connector","kv_role":"kv_both","kv_connector_extra_config":{"lmcache.mp.host":"localhost","lmcache.mp.port":5555'"$ipc"'}}') ;;
  *) exit 2 ;;
esac
exec vllm serve /models/generation "${params[@]}" "${@:5}"
