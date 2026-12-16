"""Audit live FIFO batches and compare scheduled predictions with completed-subset tails."""

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

from dispatch_cases import WORKLOADS, offers
from dispatch_report import audit_ramp, compare, p95, summarize
from fleet_calibration import DEC, Curves, need, rows, sha
from fleet_report import write
from sglang_report import verify
from tail_cases import key, schedule, trials
from tail_model import STEPS, Probes, predict
from trace_cases import FIXTURE

OLD = Path("results/2026-12-11-simulated-fleet/holdouts.csv")


def audit_batches(run, events, lengths):
    """Include active work after the client withdrew or timed out."""
    offered = {key(e): e for e in events}
    actual = {key(r): r for r in run["rows"]}
    need(
        len(actual) == len(offered) == len(events) and actual.keys() == offered.keys(),
        "Missing or duplicate offer",
    )
    admitted = dict(run["admitted"])
    need(
        len(admitted) == len(run["admitted"])
        and set(admitted) == {k for k, r in actual.items() if r["status"] != "rejected"},
        "Missing or duplicate admission",
    )
    times = list(admitted.values())
    need(
        times == sorted(times)
        and all(math.isfinite(t) and t >= offered[k]["at"] - 1 for k, t in admitted.items()),
        "Invalid release",
    )
    groups = {}
    last = 0
    previous = None
    for b in run["batches"]:
        n = b["dispatch"]
        need(previous is None or n == previous + 1, "Dispatch gap")
        previous = n
        need(last <= b["start"] < b["end"] <= 1000 * run["seconds"] + 1, "Overlapping dispatch")
        last = b["end"]
        need(0 < len(b["items"]) <= 16, "Invalid width")
        compatible = set()
        for k in b["items"]:
            need(
                k in admitted and k not in groups and admitted[k] <= b["start"],
                "Invalid or duplicate dispatch",
            )
            e = offered[k]
            r = actual[k]
            compatible.add((e["kind"], lengths[e["name"]]))
            need(r["status"] in ("ok", "timeout", "withdrawn"), "Expired job ran")
            if e["kind"] == "cold":
                need(
                    len(b["items"]) == 1 and r["state_tokens"] == lengths[e["name"]],
                    "Unexpected encode",
                )
            if r["status"] == "ok":
                t = r["timing"]
                need(
                    t["dispatch"] == n
                    and t["batch_requests"] == len(b["items"])
                    and abs(t["queue_ms"] + admitted[k] - b["start"]) < 2
                    and t["service_ms"] <= b["end"] - b["start"] + 0.01,
                    "Dispatch timing mismatch",
                )
            groups[k] = b
        need(len(compatible) == 1, "Incompatible query batch")
    need(
        all(k in groups for k, r in actual.items() if r["status"] == "ok"),
        "Missing successful dispatch",
    )
    return groups


def parse(root):
    verify(root)
    need((root / "exit-code.txt").read_text().strip() == "0", "Failed trial")
    with (root / "tail.jsonl").open() as f:
        records = [json.loads(line) for line in f]
    by = defaultdict(list)
    for r in records:
        by[r["experiment"]].append(r)
    need(
        Counter(r["experiment"] for r in records)
        == dict(
            calibration=8,
            costs=1,
            probe=9,
            question=24,
            reference=48,
            prepared=1,
            ramp=24,
            drained=1,
        ),
        "Missing or duplicate records",
    )
    (prepared,) = by["prepared"]
    need(
        prepared["fixture"] == sha(FIXTURE)
        and "L4" in by["drained"][0]["gpu"]
        and records[-1]["experiment"] == "drained",
        "Device or fixture drift",
    )
    model = dict(
        line.split("=", 1)
        for line in Path("serving/models.env").read_text().splitlines()
        if line.startswith("DEC_")
    )
    prior = json.loads((DEC / "provenance.json").read_bytes())["engines"]["decider"]
    need(
        prepared["revision"] == model["DEC_REV"]
        and prepared["namespace"] == prior["backend_namespace"],
        "Revision or backend drift",
    )
    need(all(not r.get("memory", {}).get("ooms") for r in records), "OOM")
    refs = {(r["workload"], r["name"]): r for r in by["reference"]}
    lengths = {}
    for w in WORKLOADS:
        lengths[w] = dict(prepared["cold_tokens"])
        for e in offers(w):
            if e["kind"] != "cold":
                r = refs[w, e["name"]]
                need(r["digest"] == e["digest"] and r["tokens"] > 0, "Reference mismatch")
                if e["phase"] == "low":
                    compare(r["answer"], r["answer"], list(e["question"]["criteria"]))
                lengths[w][e["name"]] = r["tokens"]
    need(len(refs) == 48 and len(prepared["cold_tokens"]) == 7, "Duplicate reference")
    need(
        [(r["workload"], r["condition"], r["repeat"]) for r in by["ramp"]] == list(trials()),
        "Wrong matrix or order",
    )
    calibration = by["probe"] + by["question"]
    need(
        max(records.index(r) for r in calibration)
        < records.index(prepared)
        < records.index(by["ramp"][0]),
        "Calibration overlapped scoring",
    )
    controls = {(r["tier"], r["size"], r["questions"]): r for r in by["calibration"]}
    need(
        set(controls)
        == {(tier, n, k) for tier in ("gpu", "cpu") for n in (1024, 4096) for k in (1, 4)},
        "Invalid calibration matrix",
    )
    margin = by["costs"][0]["query_ms"]
    single = [controls["gpu", n, 1]["timings"][0] for n in (1024, 4096)]
    need(
        all(r["clients"] == 1 and r["batch_requests"] == 1 for r in single)
        and math.isclose(median(r["service_ms"] for r in single), margin),
        "Dispatch budget mismatch",
    )
    need(
        0 < margin < 500
        and all(math.isfinite(r["service_ms"]) and r["service_ms"] > 0 for r in calibration),
        "Invalid service controls",
    )
    return (
        by["ramp"],
        refs,
        dict(
            calibration=calibration,
            lengths=lengths,
            margin_ms=margin,
            single_query_ms=[r["service_ms"] for r in single],
            namespace=prepared["namespace"],
            model=model,
            fixture=prepared["fixture"],
        ),
    )


def tail_stats(data):
    completed = sorted(
        (r for r in data if r["kind"] != "cold" and r["status"] == "ok"),
        key=lambda r: (r["latency_ms"], r["name"]),
    )
    need(completed, "No completed decisions")
    rank = math.ceil(0.95 * len(completed))
    r = completed[rank - 1]
    return dict(
        completed=len(completed),
        rank=rank,
        needed_over_500=len(completed) - rank + 1,
        over_500=sum(x["latency_ms"] > 500 for x in completed),
        p95_ms=r["latency_ms"],
        rank_offer=key(r),
        rank_queue_ms=r["queue_ms"],
        rank_service_ms=r["service_ms"],
        rank_other_ms=r["latency_ms"] - r["queue_ms"] - r["service_ms"],
    )


def comparison(sim, actual, seconds):
    by_key = {key(r): r for r in actual if r["kind"] != "cold"}
    observed = {k: r["latency_ms"] for k, r in by_key.items() if r["status"] == "ok"}
    predicted = {
        k: j.finish - by_key[k]["at_ms"]
        for k, j in sim.jobs.items()
        if k in by_key and j.status == "ok"
    }
    common = observed.keys() & predicted.keys()
    need(len(by_key) == 96 and common, "Invalid pairing")
    m = p95(list(observed.values()))
    s = p95(list(predicted.values()))
    hits = sum(r["won"] for r in by_key.values())
    wins = sum(sim.jobs[k].won for k in by_key)
    actual_rate = hits / seconds
    rate = wins * 1000 / sim.last
    return dict(
        measured_p95_ms=m,
        simulated_p95_ms=s,
        p95_ape=100 * abs(s - m) / m,
        measured_n=len(observed),
        simulated_n=len(predicted),
        common_n=len(common),
        measured_common_ms=p95([observed[k] for k in common]),
        simulated_common_ms=p95([predicted[k] for k in common]),
        measured_over_500=sum(v > 500 for v in observed.values()),
        simulated_over_500=sum(v > 500 for v in predicted.values()),
        measured_wins=hits,
        simulated_wins=wins,
        attainment_error_pp=100 * abs(hits - wins) / 96,
        measured_goodput=actual_rate,
        simulated_goodput=rate,
        goodput_ape=100 * abs(rate - actual_rate) / actual_rate,
        status_changes=sum(sim.jobs[k].status != r["status"] for k, r in by_key.items()),
    )


def prepare(root, dest):
    ramps, refs, inputs = parse(root)
    observed = []
    for run in ramps:
        w, c, rep = run["workload"], run["condition"], run["repeat"]
        events = schedule(w, c)
        need(
            math.isfinite(run["fill_ms"])
            and run["fill_ms"] > 0
            and run["policy"] == "fifo"
            and not run["cache"]["leases"]
            and not run["worker"].get("worker_failures"),
            "Worker did not drain",
        )
        data = audit_ramp(run, refs, events)
        groups = audit_batches(run, events, inputs["lengths"][w])
        stats = run["worker"]
        kinds = Counter(
            r["kind"] == "cold"
            for r in data
            if key(r) in groups and groups[key(r)]["items"][0] == key(r)
        )
        need(
            kinds[True] == stats["encodings"]
            and kinds[False] == stats["query_dispatches"]
            and stats["peak_queue"] <= 12
            and stats.get("discarded", 0)
            == sum(key(r) in groups and r["status"] != "ok" for r in data),
            "Inconsistent scheduler counters",
        )
        admitted = dict(run["admitted"])
        for r in data:
            name = key(r)
            b = groups.get(name, {})
            observed.append(
                dict(
                    workload=w,
                    condition=c,
                    repeat=rep,
                    seconds=run["seconds"],
                    fill_ms=run["fill_ms"],
                    phase=r["phase"],
                    name=r["name"],
                    kind=r["kind"],
                    at_ms=r["at_ms"],
                    state_tokens=inputs["lengths"][w][r["name"]],
                    lag_ms=r["lag_ms"],
                    enqueued_ms=admitted.get(name),
                    batch=b.get("dispatch"),
                    batch_start_ms=b.get("start"),
                    batch_end_ms=b.get("end"),
                    status=r["status"],
                    latency_ms=r["latency_ms"],
                    queue_ms=r["queue_ms"],
                    service_ms=r["service_ms"],
                    changed=r["changed"],
                    max_delta=r["max_delta"],
                    correct=r["correct"],
                    won=r["won"],
                )
            )
    dest.mkdir(exist_ok=True, parents=True)
    write(dest / "observations.csv", observed)
    inputs.update(
        worker_manifest_sha256=sha(root / "SHA256SUMS"),
        observations_sha256=sha(dest / "observations.csv"),
    )
    (dest / "controls.json").write_text(json.dumps(inputs, indent=2) + "\n")


def measured(data):
    result = []
    for row in data:
        r = {**row}
        for k in (
            "latency_ms",
            "queue_ms",
            "service_ms",
            "max_delta",
            "at_ms",
            "lag_ms",
            "enqueued_ms",
            "batch_start_ms",
            "batch_end_ms",
            "seconds",
            "fill_ms",
        ):
            if k in r:
                r[k] = float(r[k]) if r[k] else None
        for k in ("changed", "correct", "won", "repeat", "batch", "dispatch"):
            if k in r:
                r[k] = int(r[k]) if r[k] else None
        result.append(r)
    return result


def paired_rows(identity, decisions, simulations):
    for r in decisions:
        pair = dict(
            **identity,
            offer=key(r),
            kind=r["kind"],
            actual_status=r["status"],
            actual_ms=r["latency_ms"] if r["status"] == "ok" else None,
            actual_queue_ms=r["queue_ms"],
            actual_service_ms=r["service_ms"],
            actual_dispatch=r.get("batch", r.get("dispatch")),
        )
        for step, sim in simulations.items():
            job = sim.jobs[key(r)]
            pair[step + "_status"] = job.status
            pair[step + "_ms"] = job.finish - r["at_ms"] if job.status == "ok" else None
            pair[step + "_queue_ms"] = job.start - job.offer.at if job.start is not None else None
            pair[step + "_width"] = job.batch
        yield pair


def historical(base, pairs):
    table = []
    for w in WORKLOADS:
        sim = predict(base, None, w, "tie", {}, None, "phase12")
        for rep in range(2):
            (previous,) = rows(OLD, track="dec", case=w, repeat=rep, metric="p95_ms")
            actual = measured(rows(DEC / "offers.csv", policy="fifo", workload=w, repeat=rep))
            (run,) = rows(DEC / "runs.csv", policy="fifo", workload=w, repeat=rep)
            check = comparison(sim, actual, float(run["seconds"]))
            pairs.extend(
                paired_rows(
                    dict(workload=w, repeat=rep),
                    [r for r in actual if r["kind"] != "cold"],
                    {"phase12": sim},
                )
            )
            need(
                all(
                    math.isclose(check[k + "_p95_ms"], float(previous[k]), abs_tol=1e-6)
                    for k in ("measured", "simulated")
                ),
                "Original tail drift",
            )
            (peak,) = [r for r in actual if r["name"] == "peak-0"]
            before = sum(
                r["phase"] == "peak"
                and r["kind"] != "cold"
                and r["status"] == "ok"
                and r["dispatch"] < peak["dispatch"]
                for r in actual
            )
            table.append(
                dict(
                    workload=w,
                    repeat=rep,
                    queries_before_peak_encode=before,
                    peak_encode_wait_ms=peak["queue_ms"],
                    **tail_stats(actual),
                    **check,
                )
            )
    return table


def validation(comparisons):
    result = []
    for step in STEPS:
        for condition in ("holdout", "early", "late", "tie", "omit"):
            group = [
                r
                for r in comparisons
                if r["step"] == step
                and (
                    r["condition"] in ("early", "late")
                    if condition == "holdout"
                    else r["condition"] == condition
                )
            ]
            need(len(group) == (12 if condition == "holdout" else 6), "Missing comparison")
            tail = [r["p95_ape"] for r in group]
            rate = median(r["goodput_ape"] for r in group)
            pp = mean(r["attainment_error_pp"] for r in group)
            result.append(
                dict(
                    step=step,
                    condition=condition,
                    repeats=len(group),
                    median_p95_ape=median(tail),
                    min_p95_ape=min(tail),
                    max_p95_ape=max(tail),
                    within_20_pct=sum(x <= 20 for x in tail),
                    median_goodput_ape=rate,
                    mean_attainment_error_pp=pp,
                    passed=int(median(tail) <= 20 and rate <= 20 and pp <= 10)
                    if condition == "holdout" and step != "observed_order"
                    else None,
                )
            )
    return result


def batch_costs(identity, actual, lengths, base, fit):
    """Price each observed group once, independently of simulated admission."""
    groups = defaultdict(list)
    for r in actual:
        need(int(r["state_tokens"]) == lengths[r["name"]], "Wrong rendered length")
        if r["batch"] is not None:
            groups[r["batch"]].append(r)
    for n, group in sorted(groups.items()):
        ((kind, tokens, start, end),) = {
            (r["kind"], int(r["state_tokens"]), r["batch_start_ms"], r["batch_end_ms"])
            for r in group
        }
        width = len(group)
        delivered = [r["service_ms"] for r in group if r["status"] == "ok"]
        # If every caller left, the outer dispatch interval still measures the occupied slot.
        service = delivered[0] if delivered else end - start
        need(len(set(delivered)) <= 1 and service > 0 and start < end, "Inconsistent batch clocks")
        yield dict(
            **identity,
            dispatch=n,
            kind=kind,
            tokens=tokens,
            width=width,
            abandoned=width - len(delivered),
            measured_ms=service,
            phase12_ms=base.encode(tokens) if kind == "cold" else base.query(tokens, width),
            calibrated_ms=fit.encode(tokens) if kind == "cold" else fit.query(tokens, width),
        )


def admission_swap(identity, actual, arrivals, baseline, base, fit, lengths, margin):
    """Post-hoc test on late handoff only. Exchange two release times and keep all others."""
    tool, escalation = "peak/partner-tool", "peak/partner-escalation"
    by_key = {key(r): r for r in actual}
    t = by_key[tool]["at_ms"]
    need(t == by_key[escalation]["at_ms"] == 6360, "Partner release drift")
    first = min(arrivals[tool], arrivals[escalation])
    pending = sum(
        r["enqueued_ms"] is not None
        and r["enqueued_ms"] < first
        and r["at_ms"] + r["latency_ms"] > first
        and (r["batch_start_ms"] is None or r["batch_start_ms"] > first)
        for r in actual
    )
    swapped = arrivals.copy()
    swapped[tool], swapped[escalation] = arrivals[escalation], arrivals[tool]
    other = predict(base, fit, "handoff", "late", lengths, margin, "observed_order", swapped)
    row = dict(
        **identity,
        live_pending_before_pair=pending,
        tool_ms=arrivals[tool],
        escalation_ms=arrivals[escalation],
        live_tool=by_key[tool]["status"],
        live_escalation=by_key[escalation]["status"],
        live_p95_ms=tail_stats(actual)["p95_ms"],
    )
    for label, sim in (("recorded", baseline), ("swapped", other)):
        stats = comparison(sim, actual, by_key[tool]["seconds"])
        row[label + "_tool"] = sim.jobs[tool].status
        row[label + "_escalation"] = sim.jobs[escalation].status
        row[label + "_over_500"] = stats["simulated_over_500"]
        row[label + "_p95_ms"] = stats["simulated_p95_ms"]
    return row


def replay(source, dest):
    control = json.loads((source / "controls.json").read_bytes())
    need(
        sha(source / "observations.csv") == control["observations_sha256"]
        and sha(FIXTURE) == control["fixture"],
        "Portable input drift",
    )
    base, fit = Curves(), Probes(control["calibration"])
    inputs = defaultdict(list)
    for r in measured(rows(source / "observations.csv")):
        inputs[r["workload"], r["condition"], r["repeat"]].append(r)
    need(list(inputs) == list(trials()), "Unmatched trial matrix")
    live = []
    comparisons = []
    pairs = []
    batches = []
    swaps = []
    for (w, c, rep), actual in inputs.items():
        identity = dict(workload=w, condition=c, repeat=rep)
        events = schedule(w, c)
        need(
            [(key(r), r["kind"], r["at_ms"]) for r in actual]
            == [(key(e), e["kind"], e["at"]) for e in events],
            "Identity or timing mismatch",
        )
        lengths = control["lengths"][w]
        batches.extend(batch_costs(identity, actual, lengths, base, fit))
        (seconds,) = {r["seconds"] for r in actual}
        (fill_ms,) = {r["fill_ms"] for r in actual}
        decisions = [r for r in actual if r["kind"] != "cold"]
        need(len(decisions) == 96, "Wrong number of decisions")
        arrivals = {
            key(r): r["enqueued_ms"] if r["enqueued_ms"] is not None else r["at_ms"] + r["lag_ms"]
            for r in actual
        }
        peak = next((r for r in actual if r["name"] == "peak-0"), None)
        before = (
            sum(
                r["phase"] == "peak" and r["batch"] is not None and r["batch"] < peak["batch"]
                for r in decisions
            )
            if peak and peak["batch"]
            else None
        )
        live.append(
            {
                **identity,
                **summarize(decisions, seconds),
                **tail_stats(decisions),
                "fill_ms": fill_ms,
                "including_fill_goodput": sum(r["won"] for r in decisions)
                / (seconds + fill_ms / 1000),
                "queries_before_peak_encode": before,
                "peak_encode_start_ms": peak["batch_start_ms"] if peak else None,
                "peak_encode_service_ms": peak["service_ms"] if peak else None,
                "cold_offered": len(actual) - 96,
                "cold_done": sum(r["kind"] == "cold" and r["status"] == "ok" for r in actual),
                "query_batches": len({r["batch"] for r in decisions if r["batch"] is not None}),
            }
        )
        sims = {}
        for step in STEPS:
            sim = predict(
                base,
                fit,
                w,
                c,
                lengths,
                control["margin_ms"],
                step,
                arrivals if step == "observed_order" else None,
            )
            sims[step] = sim
            comparisons.append(dict(**identity, step=step, **comparison(sim, actual, seconds)))
        if w == "handoff" and c == "late":
            swaps.append(
                admission_swap(
                    identity,
                    actual,
                    arrivals,
                    sims["observed_order"],
                    base,
                    fit,
                    lengths,
                    control["margin_ms"],
                )
            )
        pairs.extend(
            paired_rows(
                identity,
                decisions,
                {step: sims[step] for step in ("phase12", "calibrated", "observed_order")},
            )
        )
    pooled = []
    for w in WORKLOADS:
        for c in ("early", "tie", "late", "omit"):
            group = [r for r in live if r["workload"] == w and r["condition"] == c]
            decisions = [
                r
                for (name, cond, _), trial in inputs.items()
                if (name, cond) == (w, c)
                for r in trial
                if r["kind"] != "cold"
            ]
            elapsed = sum(r["seconds"] for r in group)
            pooled.append(
                dict(
                    workload=w,
                    condition=c,
                    **summarize(decisions, elapsed),
                    p95_min_ms=min(r["p95_ms"] for r in group),
                    p95_max_ms=max(r["p95_ms"] for r in group),
                    including_fill_goodput=sum(r["won"] for r in decisions)
                    / (elapsed + sum(r["fill_ms"] for r in group) / 1000),
                    over_500=sum(r["over_500"] for r in group),
                    cold_done=sum(r["cold_done"] for r in group),
                    cold_offered=sum(r["cold_offered"] for r in group),
                )
            )
    old_pairs = []
    dest.mkdir(exist_ok=True, parents=True)
    for name, table in (
        ("historical", historical(base, old_pairs)),
        ("historical-pairs", old_pairs),
        ("pooled", pooled),
        ("runs", live),
        ("batches", batches),
        ("admission", swaps),
        ("comparisons", comparisons),
        ("validation", validation(comparisons)),
        ("pairs", pairs),
    ):
        write(dest / (name + ".csv"), table)
    print("Verified", len(live), "trials and", len(pairs), "decision offers")
    for row in validation(comparisons):
        if row["condition"] == "holdout":
            print(
                row["step"],
                round(row["median_p95_ape"], 2),
                round(row["median_goodput_ape"], 2),
                round(row["mean_attainment_error_pp"], 2),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--archive", type=Path)
    src.add_argument("--portable", type=Path)
    args = parser.parse_args()
    if args.archive:
        prepare(args.archive, args.dest)
    replay(args.portable or args.dest, args.dest)
