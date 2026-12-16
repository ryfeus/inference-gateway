# Shared readiness and weight preloading for the dedicated Ubuntu GPU host.
wait_engine() {
  local i
  for ((i=0; i<240; i++)); do
    curl -fsS --max-time 3 localhost:8001/health >/dev/null 2>&1 && return 0
    [[ "$(docker inspect -f '{{.State.Running}}' "$1")" == true ]] || break
    sleep 3
  done
  docker logs --tail 60 "$1" >&2
  return 1
}
# Large image pulls can evict the weights from the Linux page cache. Pre-read
# shards before startup so cold EBS page faults stay outside the timed trials.
preload_weights() {
  python3 - "${2:-$LAB_MODELS/generation}" > "$OUT/preload-$1.log" <<'PYTHON'
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

chunk = 16 * 1024**2
with ThreadPoolExecutor(max_workers=12) as pool:
    for shard in sorted(Path(sys.argv[1]).glob("*.safetensors")):
        with shard.open("rb") as weights:
            size = os.fstat(weights.fileno()).st_size
            def read_chunk(offset):
                return len(os.pread(weights.fileno(), chunk, offset))
            loaded = sum(pool.map(read_chunk, range(0, size, chunk)))
            if loaded != size:
                raise OSError(f"Incomplete read of {shard.name}")
        print(datetime.now(timezone.utc).isoformat(), shard.name, loaded, flush=True)
PYTHON
}
