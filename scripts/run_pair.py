"""One SSM invocation on two existing Terraform workers. Never provision from here."""

import argparse
import hashlib
import ipaddress
import json
import shlex
import subprocess
import sys
import tarfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from run_live import aws, collect

ARMS = ("split", "balanced", "tuned", "fp8")
ROUTING = ("probe", "tight", "spare")
REPLICATION = ("below", "at", "above", "public", "tight", "spare")
FAILOVER = ("short", "long")
TIERS = ("equal", "ranked", "tiered", "ranktier")
ROLES = ("trial", "peer")


def archive(
    path,
    routing=False,
    contracts=False,
    replication=False,
    failover=False,
    tiers=False,
    overhead=False,
    validation=False,
    batched=False,
):
    members = [
        "serving/models.env",
        "scripts/phase14-trial.sh",
        "scripts/gpu-host-functions.sh",
        "scripts/run_pair.py",
        "plans/phase14-disaggregation.md",
        *[
            f"benchmarks/{name}.py"
            for name in (
                "split_trial",
                "split_cases",
                "prefill_contention",
                "pressure_cases",
                "prefix_cache",
                "prefix_cache_report",
                "trial",
                "report",
                "scheduling",
            )
        ],
        *[
            f"experiments/{name}.json"
            for name in (
                "prefill-contention",
                "baseline",
                "prefix-cache",
                "cache-pressure",
                "scheduling",
                "overload",
            )
        ],
    ]
    if routing or replication or failover or batched:
        members.extend(
            ["plans/phase15-routing.md", "benchmarks/route_cases.py", "benchmarks/route_trial.py"]
        )
    if contracts:
        members.extend(
            [
                "plans/phase16-live.md",
                "plans/phase16-engine-contract.md",
                "scripts/phase16-trial.sh",
                "serving/phase10.env",
                "experiments/agent-replay-v1.json",
                "experiments/decisions.json",
                "results/2026-12-12-l4-disaggregation/provenance.json",
                *[
                    f"benchmarks/{name}.py"
                    for name in (
                        "contract_trial",
                        "engine_contract",
                        "gateway_trial",
                        "dispatch_cases",
                        "trace_cases",
                        "decision_cases",
                        "decision_trial",
                        "sglang_trial",
                    )
                ],
            ]
        )
    if replication:
        members.extend(
            [
                "plans/phase17b-prefix-replication.md",
                "benchmarks/residency_cases.py",
                "benchmarks/residency_pool.py",
                "benchmarks/replication_cases.py",
                "benchmarks/replication_trial.py",
                "benchmarks/replication_forecast.py",
                "experiments/replication-freeze.json",
            ]
        )
    if batched:
        members.extend(
            [
                "scripts/phase23-trial.sh",
                "plans/phase23-batching.md",
                "benchmarks/batching_observer.py",
                "benchmarks/batching_trial.py",
                "benchmarks/residency_pool.py",
                "benchmarks/residency_cases.py",
            ]
        )
    if failover or batched:
        members.extend(
            [
                "plans/phase19-failover.md",
                "benchmarks/failover_cases.py",
                "benchmarks/failover_trial.py",
            ]
        )
    if tiers:
        members.extend(
            [
                "plans/phase20-tier-budgets.md",
                "benchmarks/tier_cases.py",
                "benchmarks/tier_trial.py",
            ]
        )
    if validation:
        members.extend(
            [
                "plans/phase22-validation.md",
                "benchmarks/arrival_trial.py",
                "benchmarks/validation_arrivals.py",
            ]
        )
    if overhead or validation:
        members.extend(
            [
                "plans/phase21-gateway-overhead.md",
                "src/inference_lab/__init__.py",
                "src/inference_lab/admission.py",
                "src/inference_lab/main.py",
                "benchmarks/overhead_cases.py",
                "benchmarks/overhead_proxy.py",
                "benchmarks/overhead_trial.py",
            ]
        )
    with tarfile.open(path, "w:gz") as tf:
        if replication or batched:
            window = Path(".lab/17a/replay.json")
            expected = "76cb97be6ba3245ed35231fc98ec85eec567144a2be6208634087ccb1a0f1495"
            if (
                hashlib.sha256(json.dumps(json.loads(window.read_text())).encode()).hexdigest()
                != expected
            ):
                raise ValueError("Wrong Phase 17A trace window")
            tf.add(window, arcname="experiments/residency-window.json")
        for member in members:
            tf.add(member, recursive=False)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def commands(run, pair, source, digest, prefix, cells, limit, contracts=False, batched=False):
    root = f"/var/lib/inference-gateway/runs/{run}"
    script = "scripts/phase16-trial.sh" if contracts else "scripts/phase14-trial.sh"
    if batched:
        script = "scripts/phase23-trial.sh"
    return [
        "set -eu",
        f"mkdir -p {root}/out && cd {root}",
        f"aws s3 cp {shlex.quote(source)} source.tar.gz --only-show-errors",
        f"echo '{digest}  source.tar.gz' | sha256sum -c -",
        "tar xzf source.tar.gz",
        f"export RUN_ID={run} OUT={root}/out PAIR_URI={shlex.quote(prefix)}",
        f"export TRIAL={pair['trial']['address']} PEER={pair['peer']['address']}",
        'case " $(hostname -I) " in *" $TRIAL "*) ROLE=trial;; '
        '*" $PEER "*) ROLE=peer;; *) exit 2;; esac',
        "export ROLE",
        f"echo '{digest}' > out/source-sha256.txt",
        f"if flock --close -n -E 75 /var/lib/inference-gateway/gpu.lock timeout -k 30 {limit} "
        f"bash {script} {shlex.join(cells)} >out/host.log 2>&1; "
        "then rc=0; else rc=$?; fi",
        'echo "$rc" >out/exit-code.txt',
        'if [ "$rc" != 0 ]; then aws s3 cp out/exit-code.txt "$PAIR_URI/failed" '
        "--only-show-errors || true; fi",
        "(cd out && find . -type f ! -name SHA256SUMS -print0 "
        "| sort -z | xargs -0 sha256sum >SHA256SUMS)",
        'aws s3 sync out "$PAIR_URI/$ROLE" --only-show-errors',
        'exit "$rc"',
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bucket")
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument("--routing", action="store_true")
    experiment.add_argument("--contracts", action="store_true")
    experiment.add_argument("--replication", action="store_true")
    experiment.add_argument("--failover", action="store_true")
    experiment.add_argument("--tiers", action="store_true")
    experiment.add_argument("--overhead", action="store_true")
    experiment.add_argument("--validation", action="store_true")
    experiment.add_argument("--batched", action="store_true")
    parser.add_argument("cells", nargs="*")
    args = parser.parse_args()
    arms = ROUTING if args.routing else ARMS
    if args.replication:
        arms = REPLICATION
    if args.failover:
        arms = FAILOVER
    if args.tiers:
        arms = TIERS
    if args.overhead:
        arms = ("overhead",)
    if args.validation:
        arms = ("arrivals",)
    order = [f"{a}-{i}" for i in range(3) for a in arms[i:] + arms[:i]]
    if args.contracts:
        order = ["vllm", "sglang"]
    if args.batched:
        order = ["native-0", "hold-0", "refresh-0", "off-0"]
        for i in range(3):
            pools = ("tight", "spare") if i % 2 == 0 else ("spare", "tight")
            order.extend(f"{a}-{i}" for a in (*pools, "refusals", "failure"))
    cells = args.cells or order
    if len(cells) != len(set(cells)) or not set(cells) <= set(order):
        parser.error("Expected distinct arm-repeat cells")
    pair = json.load(sys.stdin)
    instances = [pair[k]["instance"] for k in ROLES]
    ips = {ipaddress.IPv4Address(pair[k]["address"]) for k in ROLES}
    if len(set(instances)) != 2 or len(ips) != 2 or not all(ip.is_private for ip in ips):
        raise ValueError("Expected distinct private workers")
    started = min(datetime.fromisoformat(v["start"]).timestamp() for v in pair.values())
    for _ in range(90):
        rows = aws(
            "ssm",
            "describe-instance-information",
            "--filters",
            "Key=InstanceIds,Values=" + ",".join(instances),
        )["InstanceInformationList"]
        if {r["InstanceId"] for r in rows if r["PingStatus"] == "Online"} == set(instances):
            break
        time.sleep(5)
    else:
        raise RuntimeError("Both hosts must register with SSM")
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    local = Path(".lab") / run
    local.mkdir()
    prefix = f"s3://{args.bucket}/runs/{run}"
    digest = archive(
        local / "source.tar.gz",
        args.routing,
        args.contracts,
        args.replication,
        args.failover,
        args.tiers,
        args.overhead,
        args.validation,
        args.batched,
    )
    source = f"s3://{args.bucket}/source/{digest}.tar.gz"
    subprocess.run(
        ["aws", "s3", "cp", str(local / "source.tar.gz"), source, "--only-show-errors"], check=True
    )
    limit = int(started + 207 * 60 - time.time())
    if limit < 300:
        raise RuntimeError("Insufficient time before collection deadline")
    lines = commands(run, pair, source, digest, prefix, cells, limit, args.contracts, args.batched)
    command = aws(
        "ssm",
        "send-command",
        "--instance-ids",
        *instances,
        "--document-name",
        "AWS-RunShellScript",
        "--parameters",
        json.dumps({"commands": lines, "executionTimeout": [str(limit + 480)]}),
        "--comment",
        f"Paired inference {run}",
    )["Command"]["CommandId"]
    for role in ROLES:
        folder = local / role
        folder.mkdir()
        record = dict(
            instance=pair[role]["instance"],
            command=command,
            uri=f"{prefix}/{role}",
            run=run,
            source_sha256=digest,
            cells=cells,
        )
        (folder / "invocation.json").write_text(json.dumps(record) + "\n")
    print(local, flush=True)
    with ThreadPoolExecutor(2) as pool:
        statuses = list(pool.map(collect, [local / k for k in ROLES]))
    return max(statuses)


if __name__ == "__main__":
    sys.exit(main())
