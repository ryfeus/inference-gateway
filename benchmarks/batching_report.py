"""Offline scoring of the registered Phase 23 matrix, including unsuccessful offers."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

import batching_evidence as evidence
from batching_comparison import controls, figure, pool_routes
from batching_trial import SINGLE
from cost_archives import aggregate
from cost_report import track, unit_cost
from failover_report import paired
from fleet_calibration import sha
from fleet_report import write
from replication_report import TOKENIZER
from report import percentile
from route_cases import require
from route_report import feedback, metrics, read
from route_trial import Client


def matching(rows, **keys):
    return [r for r in rows if all(r[k] == v for k, v in keys.items())]


def single(rows, **keys):
    (row,) = matching(rows, **keys)
    return row


def service(items, seconds):
    wins = sum(r["won"] for r in items)
    waits = [r["queue"] for r in items if "queue" in r]
    return dict(
        offers=len(items),
        wins=wins,
        rate=wins / seconds,
        seconds=seconds,
        queue95_ms=percentile(waits, 0.95),
    )


def summarize_c(case, items, seconds, stats):
    target = single(items, role="target")
    existing = [
        r for r in items if r["role"] in ("existing", "return", "fallback_blocker", "sustained")
    ]
    return dict(
        rep=case.rep,
        mode=case.mode,
        prefix=case.prefix,
        depth=case.depth,
        busy=case.busy,
        fault=case.fault,
        policy=case.policy,
        **service(items, seconds),
        target_won=target["won"],
        target_latency_ms=target["finish"] - target["at"],
        target_hit=target["hit"],
        target_attempts=target["attempts"],
        target_ttft_ms=target["ttft"],
        target_remaining_ms=target["remaining_ms"],
        existing_offers=len(existing),
        existing_wins=sum(i["won"] for i in existing),
        primary_width=stats[0]["peak_width"],
        fallback_width=stats[1]["peak_width"],
    )


def record_b(tables, g, arm, items, seconds, evicted, width):
    key = dict(arm=arm, order=g["order"], repeat=g["rep"], policy=g["policy"], shock=g["shock"])
    for phase in sorted({i["role"] for i in items} - {"trigger"}):
        detail = metrics(matching(g["rows"], phase=phase))
        detail["client_delay95_ms"] = detail.pop("queue_p95_ms")
        waits = [i["queue"] for i in items if i["role"] == phase and "queue" in i]
        tables["sweeps"].append(
            dict(**key, phase=phase, **detail, scheduler95_ms=percentile(waits, 0.95))
        )
    trigger = single(g["rows"], phase="trigger")
    data = [i for i in items if i["role"] != "trigger"]
    tables["routing"].append(
        dict(
            **key,
            **service(data, seconds),
            evictions=evicted,
            peak_width=width,
            trigger_ms=trigger["service"],
            trigger_hit=trigger.get("hit"),
            computed=sum(r["prompt"] - r["hit"] for r in data if r["ok"]),
        )
    )
    return data


def group_costs(phase, groups):
    for r in aggregate(phase, groups):
        yield {**r, **unit_cost(r["seconds"], 2, r["offers"], r["wins"], r["tokens"])}


def collect(found, lab):
    tables = defaultdict(list)
    costs = defaultdict(list)
    routing_groups = defaultdict(list)
    for tag, specs in evidence.matrix():
        dirs = found[tag]
        arm, number = tag.split("-")
        rep = int(number)
        queues = [evidence.journal(d, arm, len(specs)) for d in dirs]
        pools = []
        if arm in SINGLE or arm in ("tight", "spare"):
            pools = [evidence.lines(d / "pool.jsonl") for d in dirs]
            if arm not in SINGLE:
                pools = [p[1:] for p in pools]  # calibration
            require(all(len(p) == len(specs) for p in pools), "Pool count")
        pause = None
        for index, spec in enumerate(specs):
            name = evidence.group_name(spec)
            g = read(dirs[0] / (name + ".json.gz"))
            if arm in SINGLE:
                items = evidence.residency(g, arm, spec, pools[0][index], lab.tokenizer)
            elif isinstance(spec, tuple):
                items = evidence.routing(g, lab, arm, rep, spec, pause)
                if spec[2] == "cold":
                    pause = single(g["rows"], phase="trigger")["service"]
            else:
                items = evidence.failover(g, lab, spec)
            seconds = max(r["finish"] for r in items) / 1000
            stats = [
                evidence.audit_worker(
                    g, h, q[index], items, h == 0 and getattr(spec, "mode", None) == "kill"
                )
                for h, q in enumerate(queues)
            ]
            tables["workers"].extend(dict(cell=tag, group=name, **s) for s in stats)
            width = max(s["peak_width"] for s in stats)
            if arm in SINGLE:
                phase = "23A"
                scenario, seed, length = name.split("-")
                rep = int(seed)
                policy = arm
                for r in items:
                    tables["residency"].append(
                        dict(
                            workload=scenario,
                            seed=rep,
                            length=int(length),
                            arm=arm,
                            name=r["seq"],
                            role=r["role"],
                            hit=r["hit"],
                            won=r["won"],
                            queue_ms=r.get("queue"),
                            ttft_ms=r["ttft"],
                            peak_width=width,
                            client_delay_ms=r["submitted"] - r["at"],
                            evictions=pools[0][index]["evicted"],
                        )
                    )
                items = [r for r in items if r["role"] != "refresh"]
            elif isinstance(spec, tuple):
                phase = "23B"
                scenario, policy = f"{arm}-{spec[0]}-{spec[2]}", spec[1]
                records = [p[index] for p in pools]
                require(
                    all(
                        r["blocks"] == g["slots"] * 16 + 2
                        and r["held"] == 0
                        and r["free_after"] == r["blocks"] - 1
                        for r in records
                    ),
                    "Wrong routing pool",
                )
                evicted = sum(r["evicted"] for r in records)
                items = record_b(tables, g, arm, items, seconds, evicted, width)
                routing_groups[arm, *spec].append((items, seconds))
            else:
                phase = "23C"
                scenario = f"{spec.mode}-{spec.prefix}-{spec.busy}-{spec.fault}"
                policy = spec.policy
                tables["failover"].append(summarize_c(spec, items, seconds, stats))
                if arm == "failure":
                    event = evidence.interruption(spec, g["rows"])
                    tables["loss"].append(
                        dict(
                            **event,
                            **service(items, seconds),
                            target_won=single(items, role="target")["won"],
                        )
                    )
            payload = [
                (r["seq"], r["role"], r["won"], r["output"], r["ttft"], r["gaps"]) for r in items
            ]
            costs[phase].append((scenario, policy, rep, name, seconds, payload))
            if phase == "23C":
                classes = [
                    (r["seq"], r["kind"], r["won"], r["output"], r["ttft"], r["gaps"])
                    for r in items
                ]
                costs["class"].append((scenario, policy, rep, name, seconds, classes))
    for phase in ("23A", "23B", "23C"):
        tables["costs"].extend(group_costs(phase, costs[phase]))
    tables["classes"] = list(group_costs("23C", costs["class"]))
    tables["routing_pooled"] = list(pool_routes(routing_groups))
    tables["feedback"] = list(feedback(tables["sweeps"], tables["routing"]))
    for mode in ("base", "sustained"):
        tables["comparisons"].extend(
            dict(mode=mode, **r) for r in paired(matching(tables["failover"], mode=mode))
        )
    return tables


def protection(costs):
    for workload in ("synthetic", "public"):
        for arm in ("refresh", "hold"):

            def delta(field, kind, arm=arm, workload=workload):
                rows = matching(costs, phase="23A", kind=kind, workload=workload)
                return [
                    single(rows, policy=arm, repeat=str(i))[field]
                    - single(rows, policy="native", repeat=str(i))[field]
                    for i in range(1701, 1704)
                ]

            fraction = median(delta("attainment", "all"))
            rate = median(delta("answers_s", "all"))
            other = sum(delta("wins", "other"))
            yield dict(
                workload=workload,
                arm=arm,
                median_points=fraction * 100,
                median_rate=rate,
                net_other=other,
                delivery_win=int(fraction > 0 and rate > 0 and other >= 0),
            )


def first_returns(rows, arm):
    trials = matching(rows, workload="synthetic", name="high", arm=arm)
    require(len(trials) == 9, "Expected nine first returns")
    early = [r for r in trials if r["ttft_ms"] is not None and r["ttft_ms"] <= 5000]
    hits = sum(r["hit"] == r["length"] and r["evictions"] > 0 for r in trials)
    verdict = "confirmed"
    if early:
        verdict = (
            "reversed" if len(early) >= 5 and len({r["seed"] for r in early}) >= 2 else "weakened"
        )
    if not all(r["peak_width"] > 1 for r in trials) or (arm in ("hold", "refresh") and hits != 9):
        verdict = "untested"
    return dict(
        arm=arm,
        hits=hits,
        first_deadlines=len(early),
        wins=sum(r["won"] for r in trials),
        median_queue_ms=percentile(
            [r["queue_ms"] for r in trials if r["queue_ms"] is not None], 0.5
        ),
        status=verdict,
    )


def claims(t):
    t["first_returns"] = [first_returns(t["residency"], a) for a in SINGLE]
    t["protection"] = list(protection(t["costs"]))
    a = []
    for r in t["first_returns"]:
        if r["arm"] in ("hold", "refresh"):
            a.append(
                f"{r['arm']} {r['status']} ({r['hits']}/9 hits, "
                f"{r['first_deadlines']}/9 within five seconds, {r['wins']}/9 correct on time)"
            )
    b = matching(t["routing"], arm="tight", order="cycle")
    cold = matching(b, policy="remaining", shock="cold")
    clean = matching(b, policy="remaining", shock="clean")
    guard = matching(b, policy="guard", shock="cold")
    rule = single(t["feedback"], policy="remaining", order="cycle")
    improved = sum(
        x["wins"] > y["wins"] and x["rate"] > y["rate"] for x, y in zip(cold, clean, strict=True)
    )
    status = "confirmed" if rule["sustained"] else "reversed" if improved >= 2 else "weakened"
    if any(r["peak_width"] < 2 for r in cold):
        status = "untested"
    c = [r for r in t["failover"] if r["mode"] == "base" and r["fault"] != "healthy"]
    idle = matching(c, policy="cold", busy=0)
    busy = matching(c, policy="cold", busy=4, prefix=8192)
    waits = matching(c, policy="wait", busy=4, prefix=8192)
    comparisons = [r for r in t["comparisons"] if r["mode"] == "base" and r["fault"] != "healthy"]
    idle_pass = all(r["accepted"] for r in matching(comparisons, busy=0))
    loss = [w["existing_wins"] - r["existing_wins"] for w, r in zip(waits, busy, strict=True)]
    hurt = all(
        sum(
            r["existing_wins_vs_wait"] < 0
            for r in matching(comparisons, prefix=8192, policy="cold", busy=4, fault=f)
        )
        >= 2
        for f in ("429", "503", "saturation")
    )
    reverse = all(r["accepted"] for r in matching(comparisons, busy=4, prefix=8192, policy="cold"))
    verdict = "confirmed" if idle_pass and hurt else "weakened"
    if reverse and all(r["target_won_vs_wait"] < 0 for r in matching(comparisons, busy=0)):
        verdict = "reversed"
    if any(r["primary_width"] < 2 for r in idle + busy) or any(
        r["fallback_width"] < 2 for r in busy
    ):
        verdict = "untested"

    def wins(rows, field="wins"):
        return sum(r[field] for r in rows)

    kill = matching(t["loss"], mode="kill")
    intact = matching(t["loss"], mode="intact")
    return [
        "A. The serial protected prefixes hit 9/9 but met 0/9 first deadlines per arm. "
        + "With batching the results were "
        + " and ".join(a)
        + ".",
        f"B. The serial cascade cut timely answers from 768 to 229 of 768. Batching "
        f"({status}) yielded {wins(clean)} clean, {wins(cold)} after misplacement and "
        f"{wins(guard)} with the guard, with {rule['repeats_passed']}/3 cascade tests passing.",
        f"C. The serial idle versus busy cold fallback trade-off ({verdict}) changed from "
        f"18/18 idle and 0/9 busy 8K to {wins(idle, 'target_won')}/18 and "
        f"{wins(busy, 'target_won')}/9 under batching, with {sum(loss)} fewer timely existing "
        "answers than waiting on busy 8K (135 fewer in the matched serial groups).",
        f"Primary loss produced {wins(kill, 'clean_error')}/3 clean errors, "
        f"{wins(kill, 'tokens')} observed output tokens and {wins(intact) - wins(kill)} fewer "
        "timely answers across the three matched groups.",
    ]


def reduce(runs, tokenizer, dest, tracking=None):
    from tokenizers import Tokenizer

    require(sha(tokenizer) == TOKENIZER, "Wrong tokenizer")
    found = evidence.restore(runs)
    tables = collect(found, Client(None, None, None, Tokenizer.from_file(str(tokenizer))))
    sentences = claims(tables)
    tables["serial"] = list(controls(tables))
    dest.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write(dest / (name + ".csv"), rows)
    figure(tables, dest)
    if tracking:
        track(tables["costs"], tracking, "phase23")
    provenance = dict(
        manifests=[
            [sha(run / h / "out" / "SHA256SUMS") for h in ("trial", "peer")] for run in runs
        ],
        sources=[sha(r / "source.tar.gz") for r in runs],
        tokenizer=TOKENIZER,
        groups=sum(len(g) for _, g in evidence.matrix()),
        teardown="Separate verification required before publication",
    )
    (dest / "reduction.json").write_text(json.dumps(provenance, indent=2) + "\n")
    text = [
        "# Phase 23 · Continuous batching",
        *sentences,
        "![Matched results](batching.png)",
        "See [class and repeat costs](costs.csv), [routing sweeps](sweeps.csv), "
        "[primary loss](loss.csv) and [paired tests](comparisons.csv). "
        "Both reserved workers count through drain, including the idle peer in A. "
        "Public streams measure structural validity. Synthetic requests require the label. "
        "Class costs share elapsed time. Internal refresh and delay earn no credit.",
    ]
    (dest / "report.md").write_text("\n\n".join(text) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    reduce(args.runs, args.tokenizer, args.dest, args.tracking)
