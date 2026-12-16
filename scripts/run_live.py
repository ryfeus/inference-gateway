"""Stage a source snapshot, invoke SSM, and retain diagnostics for every invocation."""

import argparse
import hashlib
import json
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path


def aws(*args):
    data = subprocess.check_output(["aws", *args, "--output", "json"], text=True)
    return json.loads(data) if data.strip() else {}


def archive_sources(
    destination,
    phase6=False,
    phase7=None,
    phase8=None,
    phase85=None,
    phase9a=None,
    phase9b=False,
    phase9c=None,
    phase86=False,
    phase13=False,
    phase11=False,
    phase2b=None,
    phase10=None,
    phase17a=None,
    phase22=False,
    phase26=False,
):
    members = [
        "src",
        "benchmarks",
        "scripts",
        "serving",
        "experiments",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "results/2026-12-09-l4/summary.csv",
        "results/2026-12-09-l4-prefix-cache/prefix-cache.csv",
    ]
    if phase6:
        members = [
            "benchmarks/knowledge.py",
            "benchmarks/knowledge_native.py",
            "benchmarks/knowledge_restore.py",
            "benchmarks/trial.py",
            "benchmarks/report.py",
            "scripts/phase6-trial.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "experiments/baseline.json",
            "experiments/knowledge.json",
            "experiments/overload.json",
            "experiments/scheduling.json",
            "results/2026-12-10-l4-overload/requests.csv",
        ]
    if phase7:
        members = ["scripts/phase7-prepare.sh", "serving/models.env", "serving/decision"]
        if phase7 != "prepare":
            members += [
                "scripts/phase7-trial.sh",
                "scripts/gpu-host-functions.sh",
                "benchmarks/decision_cases.py",
                "benchmarks/decision_trial.py",
                "benchmarks/decision_profile.py",
                "experiments/decisions.json",
            ]
    if phase22:
        phase13 = True
    if phase8 or phase86 or phase13:
        members = ["scripts/phase8-prepare.sh", "serving/models.env", "serving/decision"]
        if phase8 != "prepare":
            members += [
                "scripts/phase8-trial.sh",
                "serving/state",
                "benchmarks/state_trial.py",
                "benchmarks/decision_cases.py",
                "benchmarks/decision_trial.py",
                "experiments/decisions.json",
            ]
    if phase86 or phase13:
        members += [
            "experiments/agent-replay-v1.json",
            "benchmarks/trace_cases.py",
            "benchmarks/dispatch_cases.py",
            "benchmarks/dispatch_trial.py",
        ]
    if phase13:
        members += ["benchmarks/tail_cases.py", "benchmarks/tail_trial.py"]
    if phase22:
        members += [
            "plans/phase22-validation.md",
            "scripts/run_live.py",
            "scripts/phase22-trial.sh",
            "benchmarks/validation_service.py",
            "results/2026-12-09-l4-scheduling/calibration.csv",
            *[
                f"benchmarks/{name}.py"
                for name in (
                    "overload",
                    "scheduling",
                    "prefill_contention",
                    "prefix_cache",
                    "prefix_cache_report",
                    "trial",
                    "report",
                )
            ],
            *[
                f"experiments/{name}.json"
                for name in (
                    "overload",
                    "scheduling",
                    "prefill-contention",
                    "prefix-cache",
                    "baseline",
                )
            ],
        ]
    if phase85 or phase9a or phase9c:
        members = [
            "scripts/phase8-prepare.sh",
            "scripts/phase8-trial.sh",
            "scripts/phase85-qwen.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "serving/decision",
            "serving/state",
            "benchmarks/decision_cases.py",
            "benchmarks/decision_trial.py",
            "benchmarks/state_trial.py",
            "benchmarks/context_trial.py",
            "benchmarks/decision_context.py",
            "experiments/decisions.json",
            "experiments/agent-decisions-v1.json",
            "experiments/decision-context-anchors.json",
        ]
    if phase9a:
        members += ["benchmarks/decider_controls.py", "experiments/knowledge.json"]
    if phase9c:
        members += [
            "benchmarks/trace_cases.py",
            "benchmarks/trace_trial.py",
            "experiments/agent-replay-v1.json",
            "experiments/knowledge.json",
            "benchmarks/candidate_trial.py",
            "serving/candidate.env",
            "scripts/phase9b-trial.sh",
        ]
    if phase9b:
        members = [
            "benchmarks/candidate_trial.py",
            "benchmarks/decision_cases.py",
            "benchmarks/decision_context.py",
            "scripts/phase9b-trial.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "serving/candidate.env",
            "experiments/decisions.json",
            "experiments/agent-decisions-v1.json",
        ]
    if phase10:
        members = [
            "scripts/phase10-trial.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "serving/phase10.env",
            "benchmarks/sglang_trial.py",
            "benchmarks/pressure_cases.py",
            "benchmarks/scheduling.py",
            "benchmarks/prefill_contention.py",
            "benchmarks/prefix_cache.py",
            "benchmarks/prefix_cache_report.py",
            "benchmarks/trial.py",
            "benchmarks/report.py",
            "experiments/baseline.json",
            "experiments/prefix-cache.json",
            "experiments/cache-pressure.json",
            "experiments/prefill-contention.json",
            "experiments/scheduling.json",
        ]
    if phase2b:
        members = [
            "scripts/phase2b-trial.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "serving/phase2.env",
            "serving/phase2-engine.sh",
            "benchmarks/cache_pressure.py",
            "benchmarks/cache_tiers.py",
            "benchmarks/pressure_cases.py",
            "benchmarks/prefix_cache.py",
            "benchmarks/prefix_cache_report.py",
            "benchmarks/trial.py",
            "benchmarks/report.py",
            "experiments/baseline.json",
            "experiments/prefix-cache.json",
            "experiments/cache-pressure.json",
            "experiments/phase2-output-hashes.json",
        ]
    if phase11:
        members = [
            "src",
            "pyproject.toml",
            "uv.lock",
            "README.md",
            "scripts/phase8-prepare.sh",
            "scripts/phase11-trial.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "serving/decision",
            "serving/state",
            "benchmarks/gateway_trial.py",
            "benchmarks/dispatch_cases.py",
            "benchmarks/decision_cases.py",
            "benchmarks/decision_trial.py",
            "benchmarks/trace_cases.py",
            "experiments/decisions.json",
            "experiments/agent-replay-v1.json",
        ]
    if phase17a:
        members = [
            "scripts/phase17a-trial.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "serving/phase2.env",
            "serving/phase2-engine.sh",
            "benchmarks/residency_cases.py",
            "benchmarks/residency_pool.py",
            "benchmarks/residency_trial.py",
            "benchmarks/prefix_cache.py",
            "benchmarks/prefix_cache_report.py",
            "benchmarks/trial.py",
            "benchmarks/report.py",
            "experiments/baseline.json",
            "experiments/cache-pressure.json",
            "experiments/prefix-cache.json",
            "experiments/overload.json",
            "plans/phase17a-prefix-residency.md",
        ]
    if phase26:
        members = [
            "scripts/phase26-trial.sh",
            "scripts/gpu-host-functions.sh",
            "serving/models.env",
            "serving/phase2.env",
            "serving/phase2-engine.sh",
            "plans/phase26-scale.md",
            "experiments/scale.json",
            "experiments/baseline.json",
            "experiments/prefix-cache.json",
            "experiments/prefill-contention.json",
            "experiments/overload.json",
            "experiments/scheduling.json",
            "results/2026-12-09-l4-scheduling/calibration.csv",
            "benchmarks/report.py",
            "benchmarks/trial.py",
            "benchmarks/prefix_cache.py",
            "benchmarks/prefix_cache_report.py",
            "benchmarks/prefill_contention.py",
            "benchmarks/scheduling.py",
            "benchmarks/overload.py",
            "benchmarks/scale_trial.py",
        ]
    inventory = Path("PUBLIC.sha256")
    allowed = (
        {line.split("  ", 1)[1] for line in inventory.read_text().splitlines()}
        if inventory.exists()
        else set()
    )
    with tarfile.open(destination, "w:gz") as tar:
        if phase17a:
            window = Path(".lab/17a/replay.json")
            canonical = json.dumps(json.loads(window.read_text())).encode()
            if hashlib.sha256(canonical).hexdigest() != (
                "76cb97be6ba3245ed35231fc98ec85eec567144a2be6208634087ccb1a0f1495"
            ):
                raise ValueError("Unexpected Phase 17A window")
            tar.add(window, arcname="experiments/residency-window.json")
        for member in members:
            root = Path(member)
            if root.is_dir():
                paths = sorted(Path(n) for n in allowed if n.startswith(member + "/"))
                if not paths:
                    raise ValueError(f"Missing public source inventory for {member}")
            else:
                paths = [root]
            for path in paths:
                if not path.is_file() or path.resolve() != Path.cwd() / path:
                    raise ValueError(f"Missing or unsafe trial input: {path}")
                tar.add(path, arcname=str(path), recursive=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", nargs="?")
    parser.add_argument("bucket", nargs="?")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", dest="prepare_engine", action="store_const", const="all")
    mode.add_argument("--prepare-engine", choices=["generation", "decision"])
    mode.add_argument(
        "--phase2b",
        choices=["all", "off", "bf16", "fp8", "tiers", "old-off", "old-native", "lmcache"],
    )
    mode.add_argument(
        "--phase10", choices=["all", "radix", "hicache", "separate", "mixed", "lpm", "priority"]
    )
    mode.add_argument(
        "--phase17a",
        choices=["all", "off", "native", "refresh", "hold", "old-off", "old-native", "lmcache"],
    )
    mode.add_argument("--phase2", action="store_true")
    mode.add_argument("--phase3", action="store_true")
    mode.add_argument("--phase9c", choices=["decider", "qwen35-off", "qwen35-on", "clm"])
    mode.add_argument("--phase9b", action="store_true")
    mode.add_argument("--phase11", action="store_true")
    mode.add_argument("--phase13", action="store_true")
    mode.add_argument("--phase22", type=int, choices=range(3))
    mode.add_argument("--phase26", action="store_true")
    parser.add_argument("--started", type=datetime.fromisoformat)
    parser.add_argument("--section", choices=("all", "tail", "service"), default="all")
    mode.add_argument("--phase86", action="store_true")
    mode.add_argument("--phase85", choices=["decider", "off", "on"])
    mode.add_argument(
        "--phase9a", choices=["decider", "qwen3-off", "qwen3-on", "qwen35-off", "qwen35-on"]
    )
    mode.add_argument("--phase6", action="store_true")
    mode.add_argument(
        "--phase8",
        nargs="?",
        const="all",
        choices=["prepare", "all", "primary", "policies", "lifecycle", "mutation"],
    )
    mode.add_argument(
        "--phase7",
        nargs="?",
        const="both",
        choices=["prepare", "both", "decider", "qwen", "qwen-split"],
    )
    mode.add_argument(
        "--resume",
        type=Path,
        metavar="RUN_DIR",
        help="collect an existing SSM run from its local invocation.json",
    )
    args = parser.parse_args()
    if args.resume:
        if args.instance or args.bucket:
            parser.error("--resume takes only the local run directory")
        return collect(args.resume)
    if not args.instance or not args.bucket:
        parser.error("a new run requires instance and bucket")
    if args.phase26 and (not args.started or not args.started.tzinfo):
        parser.error("The L40S trial requires the original provisioning timestamp")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run = f"{stamp}-{uuid.uuid4().hex[:8]}"
    prefix = f"s3://{args.bucket}/runs/{run}"
    local = Path(".lab") / run
    local.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / "source.tar.gz"
        archive_sources(
            archive,
            phase6=args.phase6,
            phase7=args.phase7,
            phase8=args.phase8,
            phase86=args.phase86,
            phase13=args.phase13,
            phase22=args.phase22 is not None,
            phase26=args.phase26,
            phase11=args.phase11,
            phase2b=args.phase2b,
            phase10=args.phase10,
            phase17a=args.phase17a,
            phase85=args.phase85,
            phase9a=args.phase9a,
            phase9b=args.phase9b,
            phase9c=args.phase9c,
        )
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if args.phase26:
            (local / "source.tar.gz").write_bytes(archive.read_bytes())
        source = f"s3://{args.bucket}/source/{digest}.tar.gz"
        subprocess.run(["aws", "s3", "cp", str(archive), source, "--only-show-errors"], check=True)
    script = (
        f"scripts/prepare-host.sh {args.prepare_engine}"
        if args.prepare_engine
        else "scripts/trial.sh"
    )
    if args.phase26:
        script = "scripts/phase26-trial.sh"
    elif args.phase2:
        script = "scripts/phase2-trial.sh"
    elif args.phase17a:
        script = "scripts/phase17a-trial.sh " + args.phase17a
    elif args.phase10:
        script = "scripts/phase10-trial.sh " + args.phase10
    elif args.phase2b:
        script = "scripts/phase2b-trial.sh " + args.phase2b
    elif args.phase3:
        script = "scripts/phase3-trial.sh"
    elif args.phase6:
        script = "scripts/phase6-trial.sh"
    elif args.phase7:
        script = (
            "scripts/phase7-prepare.sh"
            if args.phase7 == "prepare"
            else "scripts/phase7-trial.sh " + args.phase7
        )
    elif args.phase11:
        script = "scripts/phase11-trial.sh"
    elif args.phase22 is not None:
        if not args.started or not args.started.tzinfo:
            parser.error("Phase 22 requires the original provisioning timestamp")
        script = f"scripts/phase22-trial.sh {args.phase22} {args.section}"
    elif args.phase13:
        script = "scripts/phase8-trial.sh tail"
    elif args.phase86:
        script = "scripts/phase8-trial.sh dispatch"
    elif args.phase9c:
        if args.phase9c == "decider":
            script = "scripts/phase8-trial.sh trace"
        elif args.phase9c == "clm":
            script = "scripts/phase9b-trial.sh trace"
        else:
            script = f"scripts/phase85-qwen.sh {args.phase9c.split('-')[1]} qwen35 trace"
    elif args.phase9b:
        script = "scripts/phase9b-trial.sh"
    elif args.phase9a:
        if args.phase9a == "decider":
            script = "scripts/phase8-trial.sh decision-baseline"
        else:
            model, cache_mode = args.phase9a.split("-")
            script = f"scripts/phase85-qwen.sh {cache_mode} {model}"
    elif args.phase85:
        script = (
            "scripts/phase8-trial.sh context"
            if args.phase85 == "decider"
            else "scripts/phase85-qwen.sh " + args.phase85
        )
    elif args.phase8:
        script = (
            "scripts/phase8-prepare.sh"
            if args.phase8 == "prepare"
            else "scripts/phase8-trial.sh " + args.phase8
        )
    # Isolate each invocation and serialize use of the single GPU.
    root = f"/var/lib/inference-gateway/runs/{run}"
    lines = [
        "set -eu",
        f"mkdir -p {root}/out",
        f"cd {root}",
        f"aws s3 cp {shlex.quote(source)} source.tar.gz --only-show-errors",
        f"echo '{digest}  source.tar.gz' | sha256sum -c -",
        "tar xzf source.tar.gz",
        f"export RUN_ID={run} OUT={root}/out ARTIFACT_URI={shlex.quote(prefix)}",
        f"echo '{digest}' > out/source-sha256.txt",
        # Only the flock parent owns the descriptor. Background samplers may outlive bash.
        f"if flock --close -n -E 75 /var/lib/inference-gateway/gpu.lock bash {script} "
        "> out/host.log 2>&1; "
        "then rc=0; else rc=$?; fi",
        'if [ "$rc" -eq 75 ]; then echo "GPU trial lock busy" >> out/host.log; fi',
        "echo $rc > out/exit-code.txt",
        "(cd out && find . -type f ! -name SHA256SUMS -print0 "
        "| sort -z | xargs -0 sha256sum > SHA256SUMS)",
        f"aws s3 sync out {shlex.quote(prefix)} --only-show-errors",
        "tail -25 out/host.log",
        "exit $rc",
    ]
    for _ in range(90):
        rows = aws(
            "ssm",
            "describe-instance-information",
            "--filters",
            f"Key=InstanceIds,Values={args.instance}",
        )["InstanceInformationList"]
        if rows and rows[0]["PingStatus"] == "Online":
            break
        time.sleep(5)
    else:
        raise RuntimeError("Instance did not register with SSM")
    if args.phase22 is not None:
        remaining = int(args.started.timestamp() + 207 * 60 - time.time())
        if not 300 <= remaining <= 207 * 60:
            raise RuntimeError("Invalid Phase 22 work window")
        lines = [
            line.replace("gpu.lock bash ", f"gpu.lock timeout -k 30 {remaining} bash ")
            for line in lines
        ]
    if args.phase26:
        # Recompute on the host after SSM delivery, using the original Terraform clock.
        until = int(args.started.timestamp()) + 207 * 60
        if not 300 <= until - time.time() <= 207 * 60:
            raise RuntimeError("Invalid L40S work window")
        index = next(i for i, line in enumerate(lines) if line.startswith("if flock "))
        lines[index:index] = [
            f"left=$(({until} - $(date -u +%s)))",
            'test "$left" -ge 300 && test "$left" -le 12420 || exit 1',
        ]
        lines = [
            line.replace("gpu.lock bash ", 'gpu.lock timeout -k 30 "$left" bash ') for line in lines
        ]
    command = aws(
        "ssm",
        "send-command",
        "--instance-ids",
        args.instance,
        "--document-name",
        "AWS-RunShellScript",
        "--parameters",
        json.dumps({"commands": lines, "executionTimeout": ["13800"]}),
        "--comment",
        f"Inference lab {run}",
    )["Command"]["CommandId"]
    (local / "invocation.json").write_text(
        json.dumps(
            {
                "instance": args.instance,
                "command": command,
                "uri": prefix,
                "run": run,
                "source_sha256": digest,
            }
        )
        + "\n"
    )
    print(f"Run {run} · SSM {command} · {prefix}", flush=True)
    return collect(local)


def collect(local):
    record = json.loads((local / "invocation.json").read_text())
    while True:
        response = subprocess.run(
            [
                "aws",
                "ssm",
                "get-command-invocation",
                "--command-id",
                record["command"],
                "--instance-id",
                record["instance"],
                "--output",
                "json",
            ],
            capture_output=True,
            text=True,
        )
        if response.returncode:
            if "InvocationDoesNotExist" not in response.stderr:
                raise RuntimeError(response.stderr)
        else:
            result = json.loads(response.stdout)
            if result["Status"] not in {"Pending", "InProgress", "Delayed", "Cancelling"}:
                break
        time.sleep(10)
    subprocess.run(
        ["aws", "s3", "sync", record["uri"], str(local / "out"), "--only-show-errors"], check=True
    )
    manifest = local / "out" / "SHA256SUMS"
    if not manifest.exists():
        print(result["StandardErrorContent"], file=sys.stderr)
        raise RuntimeError("Missing final artifact manifest")
    for line in manifest.read_text().splitlines():
        expected, member = line.split("  ", 1)
        path = (manifest.parent / member).resolve()
        if not path.is_relative_to(manifest.parent.resolve()):
            raise ValueError("Invalid artifact path")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch: {member}")
    print(result["StandardOutputContent"], result["StandardErrorContent"], flush=True)
    return 0 if result["Status"] == "Success" else 1


if __name__ == "__main__":
    sys.exit(main())
