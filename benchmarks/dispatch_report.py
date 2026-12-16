"""Audit the complete restored Phase 8.6 run and produce portable evidence."""

import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path
from statistics import mean

from decision_trial import validate
from dispatch_cases import BUDGETS, LENGTHS, PHASES, POLICIES, SHAPES, WINDOWS, WORKLOADS, offers
from trace_cases import FIXTURE

MIB = 2**20


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None


def compare(a, ref, keys):
    p = validate(a["choice"], a["probabilities"], keys)
    q = validate(ref["choice"], ref["probabilities"], keys)
    top = sorted(q, reverse=True)
    return dict(
        changed=int(a["choice"] != ref["choice"]),
        reference_margin=top[0] - top[1],
        max_delta=max(abs(x - y) for x, y in zip(p, q, strict=True)),
    )


def matrix(data, fields, *dimensions):
    actual = Counter(tuple(r[k] for k in fields) for r in data)
    require(actual == Counter(product(*dimensions)), f"Missing or duplicate cells for {fields}")


def summarize(rows, seconds):
    completed = [r for r in rows if r["status"] == "ok"]
    totals = Counter(r["status"] for r in rows)
    wins = sum(r["won"] for r in rows)
    require(seconds > 0 and math.isfinite(seconds) and rows, "Invalid measurement interval")
    return dict(
        offered=len(rows),
        completed=len(completed),
        correct=sum(r["correct"] for r in rows),
        correct_on_time=wins,
        goodput=wins / seconds,
        attainment=wins / len(rows),
        seconds=seconds,
        rejected=totals["rejected"],
        expired=totals["expired"],
        withdrawn=totals["withdrawn"],
        timeout=totals["timeout"],
        p95_ms=p95([r["latency_ms"] for r in completed]),
        p95_queue_ms=p95([r["queue_ms"] for r in completed]),
        p95_service_ms=p95([r["service_ms"] for r in completed]),
        choice_changes=sum(r["changed"] or 0 for r in rows),
        max_probability_delta=max((r["max_delta"] for r in completed), default=None),
    )


def audit_ramp(run, refs, events=None):
    if events is None:
        events = offers(run["workload"])
    require(len(run["rows"]) == len(events), "Incomplete open-loop stream")
    require(
        run["initial"]["entries"] == len({e["state"] for e in events if e["kind"] != "cold"}),
        "Wrong initial working set",
    )
    checked = []
    for r, e in zip(run["rows"], events, strict=True):
        for key in ("phase", "name", "kind", "at"):
            require(r[key] == e[key], "Offer identity or clock mismatch")
        status = r["status"]
        require(
            status in ("ok", "withdrawn", "expired", "timeout", "rejected"), "Unexpected outcome"
        )
        require(
            -1 <= r["lag_ms"] <= r["latency_ms"]
            and r["at"] + r["latency_ms"] <= run["seconds"] * 1000 + 1,
            "Impossible latency",
        )
        if status == "withdrawn":
            require(e.get("withdraw") is not None, "Spurious withdrawal")
        if e["kind"] == "cold":
            require(status in ("ok", "rejected"), "Unexpected registration result")
            if status == "ok":
                require(r["registration"] == "encoded", "Cold state reused")
        timing = r.get("timing", {})
        if status == "ok":
            require(
                all(
                    math.isfinite(timing[k]) and timing[k] >= 0
                    for k in ("queue_ms", "service_ms", "estimated_ms")
                ),
                "Invalid dispatch metrics",
            )
        row = dict(
            policy=run["policy"],
            workload=run["workload"],
            repeat=run["repeat"],
            phase=e["phase"],
            kind=e["kind"],
            name=e["name"],
            at_ms=e["at"],
            deadline_ms=e.get("deadline"),
            status=status,
            reason=r.get("reason"),
            lag_ms=r["lag_ms"],
            latency_ms=r["latency_ms"],
            queue_ms=timing.get("queue_ms"),
            service_ms=timing.get("service_ms"),
            estimated_ms=timing.get("estimated_ms"),
            batch_requests=timing.get("batch_requests"),
            dispatch=timing.get("dispatch"),
            choice=None,
            reference=None,
            changed=None,
            reference_margin=None,
            max_delta=None,
            correct=0,
            won=0,
        )
        if e["kind"] != "cold" and status == "ok":
            ref = refs[run["workload"], e["name"]]
            require(e["digest"] == r["digest"] == ref["digest"], "Mismatched replay content")
            a = r["answer"]
            row.update(compare(a, ref["answer"], list(e["question"]["criteria"])))
            correct = a["choice"] in e["acceptable"]
            row.update(
                choice=a["choice"],
                reference=ref["answer"]["choice"],
                correct=int(correct),
                won=int(correct and r["latency_ms"] <= e["deadline"]),
            )
        checked.append(row)
    return checked


def ramps(groups, tables):
    refs = {(r["workload"], r["name"]): r for r in groups["reference"]}
    expected = {(w, e["name"]): e for w in WORKLOADS for e in offers(w) if e["kind"] != "cold"}
    require(
        len(refs) == len(groups["reference"]) and refs.keys() == expected.keys(),
        "Reference set mismatch",
    )
    for k, e in expected.items():
        ref = refs[k]
        require(ref["digest"] == e["digest"], "Incorrect reference content")
        validate(
            ref["answer"]["choice"], ref["answer"]["probabilities"], list(e["question"]["criteria"])
        )
    matrix(groups["ramp"], ("workload", "policy", "repeat"), WORKLOADS, POLICIES, range(2))
    by_policy = defaultdict(list)
    elapsed = Counter()
    fill = Counter()
    for r in groups["ramp"]:
        info = {k: r[k] for k in ("workload", "policy", "repeat")}
        rows = audit_ramp(r, refs)
        tables["offers"].extend(rows)
        decisions = [row for row in rows if row["kind"] != "cold"]
        key = r["workload"], r["policy"]
        by_policy[key].extend(decisions)
        elapsed[key] += r["seconds"]
        fill[key] += r["fill_ms"] / 1000
        samples = r["samples"]
        counts = r["worker"]
        cache = r["cache"]
        require(
            samples
            and cache["leases"] == 0
            and cache["gpu_reserved_bytes"] == 0
            and not counts.get("worker_failures"),
            "Failed drain",
        )
        require(
            counts["peak_queue"] <= 12
            and counts["peak_work_ms"] <= POLICIES[r["policy"]].get("work_ms", math.inf) + 1e-6,
            "Dispatch bound violated",
        )
        require(
            all(x["resident"] + x["reserved"] <= 1024 * MIB for x in samples), "KV budget exceeded"
        )
        cold = [x for x in rows if x["kind"] == "cold"]
        tables["runs"].append(
            dict(
                **info,
                **summarize(decisions, r["seconds"]),
                cold_accepted=sum(x["status"] == "ok" for x in cold),
                cold_offered=len(cold),
                fill_ms=r["fill_ms"],
                initial_mib=r["initial"]["bytes"] / MIB,
                final_mib=cache["bytes"] / MIB,
                peak_reserved_kv_mib=max(x["reserved"] for x in samples) / MIB,
                peak_leases=max(x["leases"] for x in samples),
                final_leases=cache["leases"],
                peak_queue=counts["peak_queue"],
                peak_work_ms=counts["peak_work_ms"],
                p95_release_lag_ms=p95([x["lag_ms"] for x in rows]),
                discarded=counts.get("discarded", 0),
                wasted_ms=counts.get("wasted_ms", 0),
                queue_refused=counts.get("queue_rejected", 0),
                work_refused=counts.get("work_rejected", 0),
                peak_allocated_mib=r["memory"]["peak_allocated"] / MIB,
                peak_allocator_reserved_mib=r["memory"]["peak_reserved"] / MIB,
            )
        )
        start = 0
        for phase, (ms, _) in PHASES.items():
            sub = [x for x in samples if start <= x["at_ms"] < start + ms]
            require(sub, "Missing phase samples")
            for kind in ("urgent", "regular", "all"):
                part = [x for x in decisions if x["phase"] == phase and kind in ("all", x["kind"])]
                tables["phases"].append(
                    dict(
                        **info,
                        phase=phase,
                        kind=kind,
                        **summarize(part, ms / 1000),
                        peak_queue=max(x["queue"] for x in sub),
                        end_queue=sub[-1]["queue"],
                        busy_fraction=mean(x["active"] is not None for x in sub),
                    )
                )
            start += ms
    for (workload, policy), rows in by_policy.items():
        for kind in ("all", "urgent", "regular"):
            part = [x for x in rows if kind in ("all", x["kind"])]
            tables["policies"].append(
                dict(
                    workload=workload,
                    policy=policy,
                    kind=kind,
                    **summarize(part, elapsed[workload, policy]),
                    seconds_including_fill=elapsed[workload, policy] + fill[workload, policy],
                    goodput_including_fill=sum(r["won"] for r in part)
                    / (elapsed[workload, policy] + fill[workload, policy]),
                )
            )


def controls(groups, tables):
    matrix(groups["blocking"], ("size", "repeat"), LENGTHS, range(2))
    for r in groups["blocking"]:
        tables["blocking"].append(
            dict(
                size=r["size"],
                tokens=r["tokens"],
                repeat=r["repeat"],
                encode_ms=r["encode_ms"],
                urgent_wait_ms=r["query"]["queue_ms"],
                urgent_service_ms=r["query"]["service_ms"],
                elapsed_ms=r["elapsed_ms"],
                peak_allocated_mib=r["memory"]["peak_allocated"] / MIB,
            )
        )
    matrix(groups["batch"], ("mode", "window", "repeat"), SHAPES, WINDOWS, range(2))
    for r in groups["batch"]:
        require([x["index"] for x in r["rows"]] == [0, 1, 2, 0, 3, 1, 2, 3], "Batch offer mismatch")
        deltas = [
            compare(x["answer"], x["reference"], list(x["reference"]["probabilities"]))
            for x in r["rows"]
        ]
        dispatches = defaultdict(list)
        for x in r["rows"]:
            dispatches[x["timing"]["dispatch"]].append(x)
        for batch in dispatches.values():
            require(
                all(x["timing"]["copy_bound_bytes"] <= 512 * MIB for x in batch),
                "KV copy budget exceeded",
            )
            require(len({x["index"] // 2 for x in batch}) == 1, "Unequal offsets mixed")
            require(
                all(x["timing"]["batch_requests"] == len(batch) for x in batch),
                "Incomplete dispatch",
            )
            if r["mode"] == "same":
                require(len({x["index"] for x in batch}) == 1, "Different handles grouped")
        tables["batching"].append(
            dict(
                mode=r["mode"],
                window=r["window"],
                repeat=r["repeat"],
                requests=len(r["rows"]),
                dispatches=len(dispatches),
                seconds=r["seconds"],
                p95_ms=p95([x["latency_ms"] for x in r["rows"]]),
                max_batch=max(map(len, dispatches.values())),
                choice_changes=sum(x["changed"] for x in deltas),
                max_probability_delta=max(x["max_delta"] for x in deltas),
                max_copy_bound_mib=max(x["timing"]["copy_bound_bytes"] for x in r["rows"]) / MIB,
                peak_allocated_mib=r["memory"]["peak_allocated"] / MIB,
            )
        )
    matrix(
        groups["pressure"],
        ("tier", "budget", "repeat", "sweep"),
        ("gpu", "cpu"),
        BUDGETS,
        range(2),
        range(2),
    )
    for r in groups["pressure"]:
        cache = r["cache"]
        require(
            r["states"] == 12
            and cache["leases"] == 0
            and cache["bytes"]
            == cache[r["tier"] + "_resident_bytes"]
            <= r["peak_bytes"]
            <= r["budget"] * MIB,
            "Invalid cache occupancy",
        )
        tables["pressure"].append(
            dict(
                tier=r["tier"],
                budget_mib=r["budget"],
                repeat=r["repeat"],
                sweep=r["sweep"],
                hits=r["hits"],
                states=r["states"],
                entries=cache["entries"],
                peak_mib=r["peak_bytes"] / MIB,
                evictions_to_date=cache.get("evictions", 0),
                coalesced_to_date=cache.get("coalesced", 0),
                encodes_to_date=r["worker"]["encodings"],
                leases=cache["leases"],
                peak_device_mib=r["memory"]["peak_allocated"] / MIB,
            )
        )
    matrix(groups["withdrawal"], ("repeat",), range(2))
    for r in groups["withdrawal"]:
        w = r["worker"]
        require(
            w["discarded"] == w["queued_cancelled"] == 1 and r["cache"]["leases"] == 0,
            "Lost withdrawal",
        )
        tables["withdrawals"].append(
            dict(
                repeat=r["repeat"],
                queued=w["queued_cancelled"],
                discarded=w["discarded"],
                wasted_ms=w["wasted_ms"],
                leases=r["cache"]["leases"],
            )
        )
    matrix(
        groups["calibration"], ("tier", "size", "questions"), ("gpu", "cpu"), (1024, 4096), (1, 4)
    )
    for r in groups["calibration"]:
        require([t["clients"] for t in r["timings"]] == [1, 4], "Incomplete calibration")
        for t in r["timings"]:
            tables["calibration"].append(
                dict(
                    tier=r["tier"],
                    tokens=r["state_tokens"],
                    questions=r["questions"],
                    candidates=r["candidates"],
                    encode_ms=r["encode_ms"],
                    clients=t["clients"],
                    batch=t["batch_requests"],
                    service_ms=t["service_ms"],
                    restore_ms=t["restore_ms"],
                    queue_ms=t["queue_ms"],
                )
            )


def reduce(source, out):
    groups = defaultdict(list)
    for line in source.read_text().splitlines():
        row = json.loads(line)
        require(not row.get("memory", {}).get("ooms"), "Device OOM")
        groups[row["experiment"]].append(row)
    require(
        set(groups)
        == {
            "smoke",
            "calibration",
            "costs",
            "reference",
            "withdrawal",
            "blocking",
            "batch",
            "pressure",
            "ramp",
            "drained",
        },
        "Unexpected experiment",
    )
    require(all(len(groups[k]) == 1 for k in ("smoke", "costs", "drained")), "Missing run boundary")
    require(
        groups["smoke"][0]["fixture"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "Changed fixture",
    )
    tables = defaultdict(list)
    controls(groups, tables)
    ramps(groups, tables)
    out.mkdir(exist_ok=True, parents=True)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    reduce(args.source, args.out)
