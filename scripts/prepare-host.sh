#!/usr/bin/env bash
set -euo pipefail
# Run under SSM on a dedicated Ubuntu GPU lab host.
export LAB_MODELS=${LAB_MODELS:-/var/lib/inference-gateway/models}
export UV_PROJECT_ENVIRONMENT=/var/lib/inference-gateway/venv
export PREPARE_ENGINE=${1:-all}
case "$PREPARE_ENGINE" in generation|decision|all) ;; *) exit 2 ;; esac
set -a
source serving/models.env
set +a
mkdir -p "$LAB_MODELS"
if mountpoint -q /opt/dlami/nvme; then
  export UV_CACHE_DIR=/opt/dlami/nvme/inference-gateway/uv-cache
  export HF_XET_CACHE=/opt/dlami/nvme/inference-gateway/xet
  mkdir -p "$UV_CACHE_DIR" "$HF_XET_CACHE"
fi
systemctl start docker
if ! docker compose version >/dev/null 2>&1; then
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y docker-compose-v2
fi
if [[ ! -x /var/lib/inference-gateway/tools/bin/uv ]]; then
  python3 -m pip --version || { apt-get update -qq && apt-get install -y python3-pip; }
  python3 -m pip install --target /var/lib/inference-gateway/tools uv==0.11.21
fi
uv=/var/lib/inference-gateway/tools/bin/uv
"$uv" sync --frozen --no-dev --extra trial --python 3.12
export PATH="$UV_PROJECT_ENVIRONMENT/bin:$PATH"
python - <<'PY'
import os
from pathlib import Path
from huggingface_hub import snapshot_download
for target, prefix in [("smoke", "SMOKE"), ("generation", "GEN"), ("decision", "DEC")]:
    stage = "generation" if target == "smoke" else target
    if os.environ["PREPARE_ENGINE"] not in ("all",stage):
        continue
    path=Path(os.environ["LAB_MODELS"])/target
    snapshot_download(os.environ[prefix+"_MODEL"], revision=os.environ[prefix+"_REV"], local_dir=path,
                      allow_patterns=["*.json","*.safetensors","*.jinja","*.txt","*.model","*.tiktoken"])
    print("Downloaded",target,flush=True)
PY
if [[ "$PREPARE_ENGINE" != decision ]]; then
  docker image inspect "$VLLM_IMAGE" >/dev/null 2>&1 || docker compose -f serving/compose.yaml pull generation
fi
if [[ "$PREPARE_ENGINE" != generation ]]; then
  docker compose -f serving/compose.yaml build decision
fi
