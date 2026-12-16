"""Collect Phase 5 engine and GPU evidence around each local admission trace."""

import base64
import gzip
import json
import shlex
import subprocess
from pathlib import Path


def run_groups(out, root, name, uri, cmd, start, bench, finished, sync):
    config = json.loads(Path("experiments/overload.json").read_text())
    start("overload", "overload")
    for rep in range(config["repeats"]):
        policies = config["policies"]
        # Alternate direction and rotate the starting policy.
        order = policies[2 * rep :] + policies[: 2 * rep]
        for policy in order if rep % 2 == 0 else reversed(order):
            label = f"{policy}-r{rep}"
            directory = out / label
            if finished(directory, directory / "complete"):
                continue
            directory.mkdir()
            host_dir = f"{root}/{label}"
            stamp = cmd(
                f"mkdir -p {host_dir}; date -u +%Y-%m-%dT%H:%M:%S.%NZ",
                "Mark the start of the private trace",
            ).strip()
            cmd(
                f"echo $$ > {host_dir}/gpu.pid; export TZ=UTC; "
                f"exec nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used "
                f"--format=csv,noheader,nounits -l 1 > {host_dir}/gpu.csv",
                "Sample L4 utilization during the finite admission trace",
                seconds=1200,
                wait=False,
            )
            try:
                bench("overload.py", directory, policy, rep)
            finally:
                encoded = cmd(
                    f"if test -s {host_dir}/gpu.pid; then "
                    f"kill $(cat {host_dir}/gpu.pid) 2>/dev/null || true; fi; "
                    f"gzip -c {host_dir}/gpu.csv | base64 -w0",
                    "Collect per-second utilization from the trial GPU",
                )
                (directory / "gpu.csv").write_bytes(gzip.decompress(base64.b64decode(encoded)))
            # Transfer only numeric timestamp, iteration, context-token and decode-token fields.
            # The full per-step evidence exceeds the SSM command output limit.
            key = f"{uri}/{label}/iterations.csv.gz"
            extraction = (
                f"docker logs --timestamps --since {shlex.quote(stamp)} {name} 2>&1 | "
                r"sed -nE 's/^([^ ]+) .*Iteration\(([0-9]+)\): [0-9]+ context requests, "
                r"([0-9]+) context tokens, [0-9]+ generation requests, "
                r"([0-9]+) generation tokens.*$/\1,\2,\3,\4/p' | "
                f"gzip -c | aws s3 cp - {shlex.quote(key)} --only-show-errors"
            )
            cmd(
                "bash -o pipefail -ec " + shlex.quote(extraction),
                "Archive numeric engine iteration measurements from the dedicated host",
                seconds=180,
            )
            subprocess.run(
                [
                    "aws",
                    "s3",
                    "cp",
                    key,
                    str(directory / "iterations.csv.gz"),
                    "--only-show-errors",
                ],
                check=True,
            )
            bench("overload_report.py", "--check-trace", directory)
            (directory / "complete").touch()
            sync()
