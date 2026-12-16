"""Phase 24. Offline unit costs based on measured drains, independent of lifecycle bounds."""

import argparse
import csv
import gzip
import io
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from cost_archives import COUNTS, PINS, ROOTS, extract
from fleet_calibration import need, sha
from fleet_report import write

PORTABLE = Path("experiments/cost-observations.csv.gz")
RATES = Path("results/2026-12-14-l4-validation/provenance.json")
EC2, DISK, IP = 0.9776, 220 * 0.08 / 720, 0.005
DESCRIPTIONS = {
    "1": (
        "Baseline generation. Short and long denote prompt families and c "
        "denotes concurrency. Open and burst each ran once. The "
        "retrospective interactive deadlines are 12/45 s."
    ),
    "3": (
        "Prefill contention. The c column in the workload is the incumbent "
        "count. Mixed runs include incumbents and arrivals. The "
        "retrospective interactive deadlines are 12/45 s."
    ),
    "5": (
        "Overload. Every policy faced the same 108 offers. The 200 "
        "rejections and 22 cancellations across policies earn no useful "
        "output."
    ),
    "14": (
        "Placement. Balanced is round robin and tuned is token-aware "
        "placement. Split uses BF16 and fp8 uses FP8. Price the four "
        "isolated shapes and mixed and seeded ramps with registered "
        "deadlines. The separate label and interference controls had no "
        "delivery objective."
    ),
    "15": (
        "Routing. Price the hotspot and each intervention separately. The "
        "trigger consumes time outside the regular-offer denominator. "
        "Counterfactual probes do not represent a dispatched policy."
    ),
    "17B": (
        "Replication. Public denotes the Mooncake window, scored for stream "
        "validity. Other workloads require the label. Below, at and above "
        "refer to cache pressure. Cyclic and shuffled serial controls stay "
        "separate from batched ramps. Internal copies earn no answers or "
        "output tokens."
    ),
    "19": (
        "Failover. Refusals pool saturation, 429 and 503 over all depths and "
        "warmth settings. Count the target, blockers, probes and other "
        "traffic once each. Include abandoned time, with no credit for "
        "abandoned output."
    ),
    "20": (
        "Tier budgets. Equal means 2,048 on each worker. Split means 512 and "
        "4,096. Count every class, including ongoing streams."
    ),
}


def unit_cost(seconds, hosts, offers, wins, tokens):
    need(
        math.isfinite(seconds)
        and seconds > 0
        and hosts in (1, 2)
        and offers >= wins >= 0
        and offers > 0
        and tokens >= wins
        and bool(wins) == bool(tokens),
        "Invalid costs or counts",
    )
    hours = seconds * hosts / 3600
    usd = EC2 * hours
    return dict(
        worker_hours=hours,
        compute_usd=usd,
        ebs_usd=hours * DISK,
        ipv4_usd=hours * IP,
        s3_usd=None,
        usd_per_answer=usd / wins if wins else None,
        usd_per_1k_tokens=1000 * usd / tokens if tokens else None,
        attainment=wins / offers,
        answers_s=wins / seconds,
    )


BATCHED = Path("results/2026-12-14-l4-batching")
BATCH_COUNTS = {"23A": 864, "23B": 36864, "23C": 6534}


def batch_costs(path):
    """Read the manifest-verified reduction, then price counts and clocks independently."""
    meta = json.loads((path / "provenance.json").read_bytes())
    ledger = path / "costs.csv"
    life = meta["lifecycle"]
    need(
        meta["phase"] == 23
        and meta["groups"] == 414
        and len(meta["manifests"]) == 1
        and len(meta["manifests"][0]) == len(set(meta["manifests"][0])) == 2
        and meta["audit"]["worker_exit_codes"] == [0, 0]
        and meta["published_sha256"]["costs.csv"] == sha(ledger),
        "Unverified Phase 23 ledger",
    )
    need(
        life["terminated_instances"] == 2
        and set(life["remaining"]) == {"volumes", "groups", "schedules", "policies", "scoped_state"}
        and all(v == 0 for v in life["remaining"].values())
        and len(life["seconds_through_verification"]) == len(life["seconds_from_clock"]) == 2
        and all(
            0 < active <= total <= 14400
            for active, total in zip(
                life["seconds_through_verification"], life["seconds_from_clock"], strict=True
            )
        ),
        "Incomplete Phase 23 teardown",
    )
    with ledger.open() as stream:
        observations = list(csv.DictReader(stream))
    for row in observations:
        need(row["phase"] in BATCH_COUNTS, "Unexpected phase")
        if row["phase"] == "23A" and row["repeat"] != "pooled":
            row["repeat"] = str(int(row["repeat"]) - 1701)
        row["workload"] = row["phase"][-1] + "-" + row["workload"]
        row["phase"] = "23"
    for spec, count in BATCH_COUNTS.items():
        need(
            sum(
                int(r["offers"])
                for r in observations
                if r["repeat"] == "pooled"
                and r["kind"] == "all"
                and r["workload"].startswith(spec[-1] + "-")
            )
            == count,
            f"Incomplete {spec}",
        )
    return observations, meta


def price(observations, *, batched=False):
    counts = dict(COUNTS)
    if batched:
        counts["23"] = sum(BATCH_COUNTS.values())
    table = {}
    cells = defaultdict(set)
    for src in observations:
        r = dict(src)
        p, w, policy, rep, kind = (r[k] for k in ("phase", "workload", "policy", "repeat", "kind"))
        key = (p, w, policy, kind)
        need(rep not in cells[key] and p in counts, "Duplicate or unknown cost input")
        cells[key].add(rep)
        for k in ("offers", "wins", "tokens"):
            r[k] = int(r[k])
        r["seconds"] = float(r["seconds"])
        r["hosts"] = 1 if p in ("1", "3", "5") else 2
        r.update(unit_cost(r["seconds"], r["hosts"], r["offers"], r["wins"], r["tokens"]))
        table[key, rep] = r
    for key, reps in cells.items():
        singles = key[0] == "1" and key[1] in ("burst", "open")
        need(reps == ({"0", "pooled"} if singles else {"0", "1", "2", "pooled"}), "Missing repeat")
        for field in ("offers", "wins", "tokens", "seconds"):
            value = sum(table[key, r][field] for r in reps - {"pooled"})
            need(math.isclose(table[key, "pooled"][field], value, abs_tol=1e-6), "Pooled drift")
    for p, count in counts.items():
        need(
            sum(
                r["offers"]
                for r in table.values()
                if r["phase"] == p and r["repeat"] == "pooled" and r["kind"] == "all"
            )
            == count,
            f"Missing Phase {p}",
        )
    return list(table.values())


def lifecycle(phase):
    """The old single-host reports include elapsed bounds in prose."""
    if phase in ("1", "3", "5"):
        return {"1": 54.6 * 60, "3": 3290, "5": 9995}[phase] / 3600
    a = json.loads((ROOTS[phase] / "provenance.json").read_bytes())
    if phase == "15":
        b = a["shared_lab"]
        return (
            2
            * (
                datetime.fromisoformat(b["verified_utc"]) - datetime.fromisoformat(b["launch_utc"])
            ).total_seconds()
            / 3600
        )
    b = a["lifecycle"]
    if phase == "14":
        return (
            sum(
                (
                    datetime.fromisoformat(b["verified_utc"]) - datetime.fromisoformat(t)
                ).total_seconds()
                for t in b["start_utc"]
            )
            / 3600
        )
    seconds = b["seconds_through_verification"]
    return (2 * seconds if phase == "17B" else sum(seconds)) / 3600


def controls(data):
    paired = {
        (r["policy"], r["repeat"]): r for r in data if r["phase"] == "5" and r["kind"] == "all"
    }
    a, b = paired["unbounded", "pooled"], paired["token-budget", "pooled"]
    lower = sum(
        paired["token-budget", str(i)]["usd_per_answer"]
        < paired["unbounded", str(i)]["usd_per_answer"]
        for i in range(3)
    )
    change = 100 * (1 - b["usd_per_answer"] / a["usd_per_answer"])
    return a, b, lower, change


def report(data, dest, batching):
    a, b, lower, change = controls(data)
    text = [
        "# Phase 24 · What did one timely answer cost?",
        "",
        (
            "**On the Phase 5 overload ramp, a 49,152-token cap cut compute cost "
            f"per timely answer by {change:.1f}%, from ${a['usd_per_answer']:.5f} "
            f"to ${b['usd_per_answer']:.5f}.** It delivered {b['wins']} of 108 on "
            f"time versus {a['wins']} with unbounded admission. It cost less per "
            f"timely answer in {lower}/3 repeats. All 56 refused offers under the "
            "cap remain in the denominator."
        ),
        "",
        (
            "Per 1,000 timely output tokens the cost fell from "
            f"${a['usd_per_1k_tokens']:.5f} to ${b['usd_per_1k_tokens']:.5f}. "
            "These synthetic streams measure valid delivery. They do not "
            "establish semantic correctness."
        ),
        "",
        (
            "![Cost per timely answer and per thousand useful tokens for six "
            "Phase 5 policies](overload.png)"
        ),
        "",
        (
            "[Contract](../../plans/phase24-cost.md) · [Class and repeat "
            "details](costs.csv) · [Provenance](provenance.json) · "
            "[Replay](../../docs/phase24-cost.md)"
        ),
        "",
        "## What is charged",
        "",
        (
            "Each policy pays for every dedicated worker from release through "
            "drain, including idle time between arrivals. Multiply summed "
            "seconds by worker count and the recorded Oregon Linux On-Demand "
            "rate of $0.9776/hour, then divide by pooled timely answers or their "
            "output tokens in thousands. A dash means no timely delivery. A "
            "class uses its group's entire clock. Do not sum class costs. The "
            "CSV keeps pooled tails separate from repeat tails."
        ),
        "",
        (
            "The following bounds include preparation, idle time, retries and "
            "cleanup. Phase 1 also includes stopped time. Phase 15 shares its "
            "deployment with Phase 16 and appears once. These are conservative "
            "lifecycle bounds, separate from service costs. The December 14 "
            "[rate record](../2026-12-14-l4-validation/provenance.json) supplies "
            "$0.005 per address-hour and $0.08/GiB-month for 220 GiB gp3 over "
            "720 hours. No archive retention or request ledger was recorded. S3 "
            "cost is unknown throughout."
        ),
        "",
        "| Phase and dated source | Worker-hours ≤ | EC2 $ ≤ | EBS $ ≤ | IPv4 $ ≤ | S3 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for phase, path in ROOTS.items():
        h = lifecycle(phase)
        source = "report.md" if phase in ("1", "3", "5") else "provenance.json"
        text.append(
            f"| [{phase} · {path.name[:10]}](../{path.name}/{source}) | {h:.4f} | "
            f"{h * EC2:.4f} | {h * DISK:.4f} | {h * IP:.4f} | Unknown |"
        )
    descriptions = dict(DESCRIPTIONS)
    h = sum(batching["lifecycle"]["seconds_through_verification"]) / 3600
    text.append(
        f"| [23 · {BATCHED.name[:10]}](../{BATCHED.name}/provenance.json) | {h:.4f} | "
        f"{h * EC2:.4f} | {h * DISK:.4f} | {h * IP:.4f} | Unknown |"
    )
    descriptions["23"] = (
        "Both workers remain reserved through every group. A measures residency "
        "with one idle peer. Public streams require valid completion. B measures "
        "routing, excluding one intervention per repeat from the offer count. "
        "C measures failover. The workload name gives mode, prefix tokens, busy "
        "fallback requests and injected refusal. In intact and kill, healthy means "
        "no pre-dispatch refusal. In-flight loss receives no credit for partial tokens."
    )
    for phase, desc in descriptions.items():
        text.extend(
            [
                "",
                f"## Phase {phase}",
                "",
                desc,
                "",
                (
                    "| Workload | Policy | Timely / offered | Timely/s | EC2 $ | "
                    "$/answer | $/1K useful tokens |"
                ),
                "|---|---|---:|---:|---:|---:|---:|",
            ]
        )
        for r in data:
            if r["phase"] == phase and r["kind"] == "all" and r["repeat"] == "pooled":
                costs = " | ".join(
                    f"{r[k]:.7f}" if r[k] is not None else "—"
                    for k in ("compute_usd", "usd_per_answer", "usd_per_1k_tokens")
                )
                text.append(
                    f"| {r['workload']} | {r['policy']} | {r['wins']}/{r['offers']} | "
                    f"{r['answers_s']:.3f} | {costs} |"
                )
    (dest / "report.md").write_text("\n".join(text) + "\n")


def figure(data, dest):
    import matplotlib.pyplot as plt

    records = sorted(
        [r for r in data if r["phase"] == "5" and r["repeat"] == "pooled" and r["kind"] == "all"],
        key=lambda r: r["usd_per_answer"],
    )
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharey=True, layout="constrained")
    for ax, metric, title in zip(
        axes,
        ("usd_per_answer", "usd_per_1k_tokens"),
        ("Timely answer", "1,000 timely output tokens"),
        strict=True,
    ):
        vals = [100 * r[metric] for r in records]
        bars = ax.barh(
            [r["policy"] for r in records],
            vals,
            color=[
                "#087f70"
                if r["policy"] == "token-budget"
                else "#ab4521"
                if r["policy"] == "unbounded"
                else "#426482"
                for r in records
            ],
            height=0.62,
        )
        ax.bar_label(bars, fmt="%.2f¢", padding=4)
        ax.set_xlim(0, max(vals) * 1.22)
        ax.set_title(title, loc="left")
        ax.spines[:].set_visible(False)
        ax.set_xticks([])
        ax.tick_params(axis="y", length=0)
    axes[0].invert_yaxis()
    fig.suptitle("Phase 5   /   L4 compute cost through drain", fontsize=16)
    fig.savefig(dest / "overload.png", dpi=160)
    plt.close(fig)


def track(data, folder, name):
    import mlflow

    folder = folder.resolve()
    folder.mkdir(exist_ok=True, parents=True)
    mlflow.set_tracking_uri("sqlite:///" + str(folder / "mlflow.db"))
    experiment = mlflow.get_experiment_by_name(name)
    eid = (
        experiment.experiment_id
        if experiment
        else mlflow.create_experiment(name, artifact_location=folder.as_uri())
    )
    for r in data:
        if r["kind"] != "all" or r["repeat"] != "pooled":
            continue
        with mlflow.start_run(
            experiment_id=eid, run_name=f"{r['phase']} {r['workload']} {r['policy']}"
        ):
            mlflow.log_params({k: r[k] for k in ("phase", "workload", "policy")})
            mlflow.log_metrics({k: v for k, v in r.items() if isinstance(v, (int, float))})


def replay(dest, source=PORTABLE, tracking=None):
    with gzip.open(source, "rt") as f:
        observations = list(csv.DictReader(f))
    extra, batching = batch_costs(BATCHED)
    observations.extend(extra)
    data = price(observations, batched=True)
    basis = json.loads(RATES.read_bytes())["cost"]["basis"]
    need(
        all(s in basis for s in ("$0.9776", "$0.005", "$0.08", "220 GiB", "720 hours")),
        "Rate drift",
    )
    dest.mkdir(exist_ok=True, parents=True)
    write(dest / "costs.csv", data)
    report(data, dest, batching)
    figure(data, dest)
    if tracking:
        track(data, tracking, "phase24")
    _, _, n, change = controls(data)
    sources = [
        PINS,
        source,
        RATES,
        Path("benchmarks/cost_archives.py"),
        Path("benchmarks/cost_report.py"),
        Path("plans/phase24-cost.md"),
        *(
            root / ("report.md" if p in ("1", "3", "5") else "provenance.json")
            for p, root in ROOTS.items()
        ),
    ]
    counts = dict(COUNTS)
    manifests = json.loads(PINS.read_bytes())
    sources.extend([BATCHED / "costs.csv", BATCHED / "provenance.json"])
    counts["23"] = sum(BATCH_COUNTS.values())
    manifests["23"] = [value for pair in batching["manifests"] for value in pair]
    meta = dict(
        mode="offline",
        worker_count=0,
        teardown="No new resources. Historical lifecycle references below.",
        verified_worker_manifests=manifests,
        counts=counts,
        rate_date="2026-12-14",
        rate_basis=basis,
        lower_cost_repeats=n,
        pooled_saving_pct=change,
        passed=change > 0 and n >= 2,
        inputs={str(p): sha(p) for p in sources},
        outputs={n: sha(dest / n) for n in ("costs.csv", "overload.png", "report.md")},
    )
    (dest / "provenance.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--tracking", type=Path)
    parser.add_argument(
        "--archives", type=Path, help="Rebuild portable observations from verified archives"
    )
    parser.add_argument("--observations", type=Path, default=PORTABLE)
    args = parser.parse_args()
    if args.archives:
        data = list(extract(args.archives, args.archives / "17a/tokenizer.json"))
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=data[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {k: round(v, 7) if isinstance(v, float) else v for k, v in row.items()} for row in data
        )
        args.observations.write_bytes(gzip.compress(buf.getvalue().encode(), mtime=0))
    replay(args.dest, args.observations, args.tracking)
