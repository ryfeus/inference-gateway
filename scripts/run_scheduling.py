"""Run the private scheduler client locally against a loopback-only L4 over AWS SSM."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import urlopen

from overload_groups import run_groups
from run_live import aws

CFG = json.loads(Path("experiments/scheduling.json").read_text())
MODELS = dict(
    line.split("=", 1)
    for line in Path("serving/models.env").read_text().splitlines()
    if line and not line.startswith("#")
)


def provenance(overload=False):
    files = [
        "scripts/run_scheduling.py",
        "benchmarks/scheduling.py",
        "benchmarks/scheduling_report.py",
        "benchmarks/trial.py",
        "benchmarks/prefill_contention.py",
        "benchmarks/prefill_report.py",
        "benchmarks/prefix_cache.py",
        "benchmarks/prefix_cache_report.py",
        "benchmarks/report.py",
        "experiments/scheduling.json",
        "experiments/prefill-contention.json",
        "serving/models.env",
        "uv.lock",
    ]
    if overload:
        files.extend(
            [
                "scripts/overload_groups.py",
                "benchmarks/overload.py",
                "benchmarks/overload_report.py",
                "experiments/overload.json",
                "results/2026-12-09-l4-scheduling/calibration.csv",
            ]
        )
    return dict(
        commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        files={name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in files},
        session_manager=subprocess.check_output(
            ["session-manager-plugin", "--version"], text=True
        ).strip(),
    )


def remote(instance, command, comment, seconds=120, wait=True):
    cid = aws(
        "ssm",
        "send-command",
        "--instance-ids",
        instance,
        "--document-name",
        "AWS-RunShellScript",
        "--parameters",
        json.dumps({"commands": ["set -eu", command], "executionTimeout": [str(seconds)]}),
        "--comment",
        comment,
    )["Command"]["CommandId"]
    if not wait:
        return cid
    until = time.monotonic() + seconds + 30
    while time.monotonic() < until:
        poll = subprocess.run(
            [
                "aws",
                "ssm",
                "get-command-invocation",
                "--instance-id",
                instance,
                "--command-id",
                cid,
                "--output",
                "json",
            ],
            capture_output=True,
            text=True,
        )
        if poll.returncode:
            if "InvocationDoesNotExist" not in poll.stderr:
                raise RuntimeError(poll.stderr)
        else:
            data = json.loads(poll.stdout)
            if data["Status"] == "Success":
                return data["StandardOutputContent"]
            if data["Status"] not in {"InProgress", "Pending", "Delayed"}:
                raise RuntimeError(data["StandardErrorContent"] + data["StandardOutputContent"])
        time.sleep(1 if seconds < 180 else 5)
    raise TimeoutError(comment)


def engine_flags(mode):
    flags = [
        "--max-num-seqs",
        str(CFG["slots"]),
        "--max-num-batched-tokens",
        str(CFG["budget"]),
        "--enable-chunked-prefill",
        "--max-model-len",
        "8448" if mode == "baseline" else str(CFG["context"]),
    ]
    if mode == "baseline":
        return [*flags, "--no-enable-prefix-caching"]
    flags.extend(["--enable-prefix-caching", "--enable-prompt-tokens-details"])
    if mode == "overload":
        flags.extend(
            [
                "--kv-cache-metrics",
                "--kv-cache-metrics-sample",
                "1",
                "--enable-logging-iteration-details",
            ]
        )
    if mode == "priority":
        flags.extend(["--scheduling-policy", "priority"])
    if mode == "prefix":
        flags.extend(
            [
                "--cache-aware-admission-window",
                str(CFG["cache_window"]),
                "--cache-aware-admission-threshold",
                "0",
            ]
        )
    return flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance")
    parser.add_argument("bucket")
    parser.add_argument(
        "--resume", type=Path, help="continue complete trace groups in an existing local run"
    )
    parser.add_argument("--overload", action="store_true", help="run Phase 5 admission trials")
    args = parser.parse_args()
    phase = 5 if args.overload else 4
    if not shutil.which("session-manager-plugin"):
        raise RuntimeError("AWS Session Manager plugin must be on PATH")
    run = (
        args.resume.name
        if args.resume
        else datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    )
    if not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{8}", run):
        raise ValueError("Invalid run directory")
    local = args.resume or Path(".lab") / run
    out = local / "out"
    out.mkdir(parents=True, exist_ok=bool(args.resume))
    uri = f"s3://{args.bucket}/runs/{run}"
    ref = dict(instance=args.instance, run=run, uri=uri, client="local SSM port forwarding")
    if args.overload:
        ref["phase"] = phase
    if args.resume and json.loads((local / "invocation.json").read_text()) != ref:
        raise ValueError("The resume destination or instance differs")
    (local / "invocation.json").write_text(json.dumps(ref) + "\n")
    inputs = {"experiments/scheduling.json": "scheduling.json", "serving/models.env": "models.env"}
    if args.overload:
        inputs.update(
            {
                "experiments/overload.json": "overload.json",
                "results/2026-12-09-l4-scheduling/calibration.csv": "historical-calibration.csv",
            }
        )
    for source, dest in inputs.items():
        if args.resume and (out / dest).read_bytes() != Path(source).read_bytes():
            raise ValueError(f"Cannot resume with different experiment inputs: {source}")
        if not args.resume:
            shutil.copyfile(source, out / dest)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    record = f"provenance-resume-{stamp}.json" if args.resume else "provenance.json"
    (out / record).write_text(json.dumps(provenance(args.overload), indent=2) + "\n")
    print(f"Phase {phase} run", run, flush=True)
    instance = args.instance
    name = f"phase{phase}-" + run.lower()
    root = "/var/lib/inference-gateway/" + name
    weights = "/var/lib/inference-gateway/models/generation"
    image = MODELS["VLLM_IMAGE"]

    # The GPU host receives model configuration and public serving commands only.
    # All experiment code, admission decisions and raw stream recording stay on the client.
    def cmd(s, comment, **kw):
        return remote(instance, s, comment, **kw)

    def sync():
        subprocess.run(["aws", "s3", "sync", str(out), uri, "--only-show-errors"], check=True)

    lease = uuid.uuid4().hex[:12]
    lease_dir = f"{root}/lease-{lease}"
    prep = (
        f"mkdir -p {weights} {root}/compiler-cache {lease_dir}; "
        f"docker image inspect {image} >/dev/null 2>&1 || docker pull {image}; "
        f"docker run --rm -v {weights}:/weights --entrypoint hf {image} "
        f"download {MODELS['GEN_MODEL']} --revision {MODELS['GEN_REV']} --local-dir /weights; "
        f"test -s {weights}/config.json && test -s {weights}/tokenizer.json "
        f"&& test -s {weights}/model.safetensors.index.json || exit 1; "
        f"cat {weights}/*.safetensors > /dev/null; touch {lease_dir}/ready; "
        f"while [ ! -f {lease_dir}/done ]; do sleep 3; done"
    )
    cmd(
        f"mkdir -p {lease_dir}; if flock -w 1200 /var/lib/inference-gateway/gpu.lock "
        f"bash -ec {shlex.quote(prep)}; then exit 0; else touch {lease_dir}/failed; exit 1; fi",
        "Hold the dedicated GPU lease and prepare the pinned public image and weights",
        seconds=13700,
        wait=False,
    )
    tunnel = None
    current = None

    def stop():
        nonlocal current
        if current:
            log = cmd(
                f"docker logs --tail 55 {name} 2>&1 || true; docker rm -f {name} >/dev/null",
                "Retain serving diagnostics and stop this run's engine",
            )
            (out / f"engine-{current}.log").write_text(log)
            current = None

    def start(mode, label):
        nonlocal current
        stop()
        flags = shlex.join(engine_flags(mode))
        cmd(
            f"docker run -d --name {name} --gpus all --shm-size 3g "
            "-e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_SERVER_DEV_MODE=1 "
            f"-p 127.0.0.1:8001:8000 -v {weights}:/models/generation:ro "
            f"-v {root}/compiler-cache:/root/.cache "
            f"{image} /models/generation --served-model-name qwen --dtype bfloat16 --enforce-eager "
            f"--gpu-memory-utilization 0.85 {flags}",
            "Start the loopback-only public vLLM server",
        )
        current = label
        for i in range(180):
            if tunnel.poll() is not None:
                raise RuntimeError("SSM tunnel exited")
            try:
                with urlopen(url + "/health", timeout=4) as response:
                    if response.status == 200:
                        return
            except OSError:
                pass
            if i % 12 == 11 and (
                cmd(
                    f"docker inspect -f '{{{{.State.Running}}}}' {name}",
                    "Check serving container health",
                ).strip()
                != "true"
            ):
                raise RuntimeError(
                    cmd(f"docker logs --tail 25 {name} 2>&1", "Read serving startup error")
                )
            time.sleep(3)
        raise TimeoutError("Serving engine readiness")

    def bench(file, *arguments):
        subprocess.run(
            [sys.executable, "benchmarks/" + file, *map(str, arguments)], check=True, env=env
        )

    def finished(path, marker):
        if marker.exists():
            return True
        if path.exists():
            partial = out / "partial"
            partial.mkdir(exist_ok=True)
            path.rename(partial / (path.name + "-" + uuid.uuid4().hex[:6]))
        return False

    try:
        # Wait for the separate preparation/lease command without copying source.
        cmd(
            f"cd {lease_dir}; for i in $(seq 1 720); do test ! -e failed || exit 1; "
            "test ! -e ready || exit 0; sleep 3; done; exit 1",
            "Wait for pinned serving dependencies",
            seconds=2200,
        )
        (out / "gpu.txt").write_text(
            cmd(
                "nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv",
                "Verify the GPU and driver",
            )
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        env = {**os.environ, "INFERENCE_LAB_GENERATION_URL": url}
        with (local / "tunnel.log").open("a") as log:
            tunnel = subprocess.Popen(
                [
                    "aws",
                    "ssm",
                    "start-session",
                    "--target",
                    instance,
                    "--document-name",
                    "AWS-StartPortForwardingSession",
                    "--parameters",
                    json.dumps({"portNumber": ["8001"], "localPortNumber": [str(port)]}),
                ],
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        if args.overload:
            run_groups(out, root, name, uri, cmd, start, bench, finished, sync)
        else:
            baseline = out / "chunked-b2048-s8"
            if not finished(baseline, out / "baseline-complete"):
                start("baseline", "baseline")
                bench("prefill_contention.py", baseline.name, out)
                (out / "baseline-complete").touch()
                sync()
            if not (out / "calibration-complete").exists():
                start("fcfs", "calibration")
                bench("scheduling.py", "calibration", out)
                (out / "calibration-complete").touch()
                sync()
            for rep in range(CFG["repeats"]):
                modes = ["fcfs", "priority", "prefix"]
                for i in range(3):
                    mode = modes[(i + rep) % 3]
                    policies = ["native-" + mode]
                    if mode == "fcfs":
                        items = [
                            "native-fcfs",
                            "gateway-fifo",
                            "gateway-shortest",
                            "gateway-deadline",
                            "gateway-fair",
                        ]
                        policies = [items[(j + 2 * rep) % len(items)] for j in range(len(items))]
                    pending = [
                        p
                        for p in policies
                        if not finished(out / f"{p}-r{rep}", out / f"{p}-r{rep}" / "complete")
                    ]
                    if pending:
                        start(mode, f"{mode}-r{rep}")
                    for policy in pending:
                        bench("scheduling.py", policy, out, "--repeat", rep)
                        (out / f"{policy}-r{rep}" / "complete").touch()
                        sync()
        stop()
        bench("overload_report.py" if args.overload else "scheduling_report.py", out)
        (out / "exit-code.txt").write_text("0\n")
        with (out / "SHA256SUMS").open("w") as f:
            for p in sorted(out.rglob("*")):
                if p.is_file() and p.name != "SHA256SUMS":
                    f.write(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(out)}\n")
        sync()
        print("Completed and archived", run, flush=True)
    finally:
        try:
            stop()
        finally:
            if tunnel and tunnel.poll() is None:
                import signal

                with contextlib.suppress(ProcessLookupError):
                    os.killpg(tunnel.pid, signal.SIGTERM)
                tunnel.wait(timeout=15)
            cmd(f"touch {lease_dir}/done", "Release the trial GPU lease")
            if args.overload:
                # A retry may reject a request that the interrupted attempt served.
                # Keep those earlier streams out of the completed trace's S3 prefix.
                for directory in out.glob("*-r[0-9]"):
                    finished(directory, directory / "complete")
            sync()


if __name__ == "__main__":
    main()
