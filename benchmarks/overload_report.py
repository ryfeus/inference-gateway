"""Validate matched load ramps, then reduce lifecycle, GPU and actual scheduler work."""

import argparse
import csv
import gzip
import json
import statistics
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from overload import CFG, CLASSES, stages
from prefill_report import write_csv
from report import percentile, track


def read(path):
    return json.loads(path.read_text())


def outcome(r):
    if r["state"] != "completed":
        return False
    slo = CFG["classes"][r["kind"]]
    return (
        r["first"] - r["arrival"] <= slo["ttft_s"]
        and r["finish"] - r["arrival"] <= slo["completion_s"]
    )


def recovery_wait(rows, start):
    before = [r["finish"] for r in rows if r["arrival"] < start and "accepted" in r]
    return max(0, max(before, default=start) - start)


def measured_steps(steps):
    """Fence by actual scheduler work, including delayed logs from earlier requests."""
    budget = 2048
    seeds = []
    for c in CLASSES.values():
        full, tail = divmod(c["prefix"] + 16, budget)
        seeds.extend([(budget, 0)] * full)
        if tail:
            seeds.append((tail, 0))
    counts = [(s[2], s[3]) for s in steps]
    starts = [i for i in range(len(counts)) if counts[i : i + len(seeds)] == seeds]
    if not starts or len(starts) > 2:
        raise ValueError("Missing or ambiguous cache-seed boundary")
    start = starts[0] + len(seeds)
    # For the first historical capture the next trace's seed sequence closes
    # the interval. New captures have dedicated post-measurement probes.
    ends = [i for i in range(start, len(counts) - 1) if counts[i : i + 2] == [(157, 0), (173, 0)]]
    if len(starts) == 2:
        ends.append(starts[1])
    if len(ends) != 1 or ends[0] <= start:
        raise ValueError("Missing or ambiguous end of scheduled work")
    fenced = steps[starts[0] : ends[0] + 1]
    if any(b[1] != a[1] + 1 for a, b in zip(fenced, fenced[1:], strict=False)):
        raise ValueError("Missing engine iterations within trace boundaries")
    return steps[start : ends[0]]


def trace_data(d):
    tr = read(d / "trace.json")
    rows = tr["requests"]
    assert [r["seq"] for r in rows] == list(range(sum(s["offers"] for s in CFG["stages"])))
    for r in rows:
        assert r["arrival"] <= r["seen"] <= r["finish"]
        if r["state"] == "completed":
            assert r["seen"] <= r["accepted"] <= r["dispatch"] <= r["first"] <= r["finish"]
            raw = read(d / f"stream-{r['seq']:02d}.json")
            assert raw["ok"] and raw["usage"]["completion_tokens"] == r["output"]
            assert raw["usage"]["prompt_tokens"] == r["input"]
            assert raw["usage"]["prompt_tokens_details"]["cached_tokens"] == r["cached"]
            assert sum(len(e["ids"]) for e in raw["events"]) == r["output"]
        elif r["state"] == "cancelled":
            assert "accepted" in r and "dispatch" not in r
        else:
            assert r["state"] == "rejected" and "accepted" not in r
        r["slo_met"] = outcome(r)
    with gzip.open(d / "iterations.csv.gz", "rt") as f:
        steps = [
            (datetime.fromisoformat(t).timestamp(), int(i), int(c), int(g))
            for t, i, c, g in csv.reader(f)
        ]
    steps = measured_steps(steps)
    finished = [r for r in rows if r["state"] == "completed"]
    after = tr["after"]
    before = tr["before"]
    diff = {k: after[k] - v for k, v in before.items()}
    reported = sum(r["cached"] for r in finished)
    inputs = sum(r["input"] for r in finished)
    assert (
        diff["prefix_cache_hits_total"] == reported
        and diff["request_prefill_kv_computed_tokens_sum"] == inputs - reported
    )
    outputs = sum(r["output"] for r in finished)
    assert outputs == diff["generation_tokens_total"]
    context = sum(s[2] for s in steps)
    decode = sum(s[3] for s in steps)
    expected = inputs - reported + outputs - len(finished)
    excess = context + decode - expected
    assert excess >= 0, f"Missing scheduled tokens: {excess}"
    gpu = []
    with (d / "gpu.csv").open() as f:
        for ts, util, mem in csv.reader(f, skipinitialspace=True):
            wall = datetime.strptime(ts, "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=UTC).timestamp()
            t = wall - tr["wall_start"]
            if 0 <= t <= tr["horizon"]:
                gpu.append(dict(t=t, util=float(util), memory_mib=float(mem)))
    assert gpu and len(gpu) >= 0.85 * tr["horizon"], "Incomplete GPU samples"
    samples = read(d / "samples.json")
    assert samples and samples[0]["t"] < 5 and tr["horizon"] - samples[-1]["t"] < 8
    observed = dict(
        context_steps_tokens=context,
        decode_steps_tokens=decode,
        excess_scheduled_tokens=excess,
        lost_seed_tokens=sum(max(0, r["expected_cached"] - r["cached"]) for r in finished),
        preemptions=diff["num_preemptions_total"],
        evicted_blocks=diff["kv_block_lifetime_seconds_count"],
        computed=diff["request_prefill_kv_computed_tokens_sum"],
        cached=reported,
        input_tokens=inputs,
        cache_hit_pct=100 * reported / inputs,
        engine_queue_mean_s=diff["request_queue_time_seconds_sum"] / len(finished),
        max_release_lag_s=max(r["seen"] - r["arrival"] for r in rows),
        missing_scrapes=len(read(d / "missing-samples.json")),
    )
    return tr, rows, gpu, samples, observed


def rates(cohort, closes, seconds):
    good = [r for r in closes if r["slo_met"]]
    completions = [r for r in closes if r["state"] == "completed"]
    return dict(
        offered=len(cohort),
        accepted=sum("accepted" in r for r in cohort),
        rejected=sum(r["state"] == "rejected" for r in cohort),
        cancelled=sum(r["state"] == "cancelled" for r in closes),
        completed=len(completions),
        successful=len(good),
        offered_rps=len(cohort) / seconds,
        accepted_rps=sum("accepted" in r for r in cohort) / seconds,
        rejected_rps=sum(r["state"] == "rejected" for r in cohort) / seconds,
        cancelled_rps=sum(r["state"] == "cancelled" for r in closes) / seconds,
        completed_rps=len(completions) / seconds,
        request_goodput=len(good) / seconds,
        output_tps=sum(r["output"] for r in completions) / seconds,
        token_goodput=sum(r["output"] for r in good) / seconds,
        cohort_slo_met=sum(r["slo_met"] for r in cohort),
        cohort_attainment_pct=100 * sum(r["slo_met"] for r in cohort) / len(cohort)
        if cohort
        else None,
    )


def build(archive, out):
    policy_rows = []
    windows = []
    reqs = []
    class_rows = []
    curves = []
    signatures = {}
    for rep in range(CFG["repeats"]):
        for policy in CFG["policies"]:
            d = archive / f"{policy}-r{rep}"
            assert (d / "complete").exists()
            tr, rows, gpu, samples, metrics = trace_data(d)
            assert tr["policy"] == policy and tr["repeat"] == rep
            sig = [
                (
                    r["sha256"],
                    r["arrival"],
                    r["stage"],
                    r["kind"],
                    r["output"],
                    r["expected_cached"],
                )
                for r in rows
            ]
            assert sig == signatures.setdefault(rep, sig)
            ident = dict(policy=policy, repeat=rep)
            for r in rows:
                reqs.append(
                    {
                        **ident,
                        **{
                            k: r.get(k)
                            for k in (
                                "seq",
                                "stage",
                                "kind",
                                "sha256",
                                "input",
                                "output",
                                "expected_cached",
                                "cached",
                                "arrival",
                                "seen",
                                "accepted",
                                "dispatch",
                                "first",
                                "finish",
                                "state",
                                "reason",
                                "slo_met",
                            )
                        },
                    }
                )
            recovery_start = next(a for s, a, b in stages() if s["name"] == "recovery")
            policy_rows.append(
                dict(
                    **ident,
                    seconds=tr["horizon"],
                    **rates(rows, rows, tr["horizon"]),
                    recovery_backlog_s=recovery_wait(rows, recovery_start),
                    queue_p95_s=percentile(
                        [r["dispatch"] - r["arrival"] for r in rows if "dispatch" in r], 0.95
                    ),
                    max_waiting=max(s["waiting"] + s["num_requests_waiting"] for s in samples),
                    max_kv_pct=100 * max(s["kv_cache_usage_perc"] for s in samples),
                    gpu_mean_pct=statistics.mean(s["util"] for s in gpu),
                    **metrics,
                )
            )
            for kind in CLASSES:
                subset = [r for r in rows if r["kind"] == kind]
                completed = [r for r in subset if r["state"] == "completed"]
                class_rows.append(
                    dict(
                        **ident,
                        kind=kind,
                        **rates(subset, subset, tr["horizon"]),
                        ttft_p95_s=percentile([r["first"] - r["arrival"] for r in completed], 0.95),
                        e2e_p95_s=percentile([r["finish"] - r["arrival"] for r in completed], 0.95),
                    )
                )
            periods = [(s["name"], a, b) for s, a, b in stages()]
            if tr["horizon"] > periods[-1][2]:
                periods.append(("drain", periods[-1][2], tr["horizon"]))
            for name, a, b in periods:

                def inside(t, start=a, end=b, horizon=tr["horizon"]):
                    return start <= t and (t < end or (end == horizon and t == end))

                cohort = [r for r in rows if r["stage"] == name]
                closes = [r for r in rows if inside(r["finish"])]
                obs = [s for s in samples if inside(s["t"])]
                util = [s["util"] for s in gpu if inside(s["t"])]
                windows.append(
                    dict(
                        **ident,
                        stage=name,
                        start_s=a,
                        duration_s=b - a,
                        **rates(cohort, closes, b - a),
                        max_waiting=max(
                            (s["waiting"] + s["num_requests_waiting"] for s in obs), default=None
                        ),
                        max_kv_pct=100 * max((s["kv_cache_usage_perc"] for s in obs), default=0)
                        if obs
                        else None,
                        mean_gpu_pct=statistics.mean(util) if util else None,
                    )
                )
            for s in samples:
                curves.append({**ident, **s})
    out.mkdir(exist_ok=True, parents=True)
    for name, data in [
        ("repeats", policy_rows),
        ("windows", windows),
        ("requests", reqs),
        ("classes", class_rows),
        ("telemetry", curves),
    ]:
        write_csv(out / f"{name}.csv", data)
    summary = []
    for policy in CFG["policies"]:
        group = [row for row in policy_rows if row["policy"] == policy]
        summary.append(
            dict(
                policy=policy,
                **{
                    k: statistics.median(r[k] for r in group)
                    for k in group[0]
                    if k not in ("repeat", "policy")
                },
            )
        )
    write_csv(out / "policies.csv", summary)
    plot(out, windows, policy_rows, reqs)
    if out == archive:
        with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
            for r in policy_rows:
                track(
                    Path(tmp),
                    f"phase5-{r['policy']}-r{r['repeat']}",
                    r,
                    {"policy": r["policy"], "repeat": r["repeat"]},
                )
            (Path(tmp) / "mlflow.db").replace(out / "mlflow.db")
    print(f"{len(policy_rows)} traces and {len(reqs)} matched offers", flush=True)


def plot(out, windows, rows, reqs):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (ax, bx) = plt.subplots(1, 2, figsize=(11, 4.6), layout="constrained")
    labels = ["Open", "Queue", "Tokens", "Cache", "Priority", "Deadline"]
    for policy, label in zip(CFG["policies"], labels, strict=True):
        series = [
            statistics.median(
                r["cohort_attainment_pct"]
                for r in windows
                if r["policy"] == policy and r["stage"] == s["name"]
            )
            for s in CFG["stages"]
        ]
        ax.plot(range(4), series, marker="o", label=label)
    ax.set_xticks(range(4), ["Low", "Rising", "Peak", "Recovery"])
    ax.set_ylabel("Offered requests meeting both SLOs (%)")
    ax.set_ylim(-3, 103)
    ax.grid(axis="y", alpha=0.25)
    ax.legend(ncol=2, fontsize=8)
    values = [[r["recovery_backlog_s"] for r in rows if r["policy"] == p] for p in CFG["policies"]]
    bx.barh(labels, [statistics.median(v) for v in values], color="#36748d")
    for i, v in enumerate(values):
        bx.scatter(v, [i] * len(v), s=18, color="#18354a", zorder=3)
    bx.invert_yaxis()
    bx.set_xlabel("Time to clear pre-recovery work (s)")
    fig.savefig(out / "attainment-and-recovery.png", dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5), layout="constrained")
    recovery = next(a for stage, a, _ in stages() if stage["name"] == "recovery")
    rates_per_min = [60 / s["spacing_s"] for s in CFG["stages"][:3]]
    offsets = range(0, 301, 5)
    markers = ["o", "s", "^", "D", "v", "X"]
    for policy, label, marker in zip(CFG["policies"], labels, markers, strict=True):
        for ax, field, scale in zip(
            axes[:2], ["request_goodput", "token_goodput"], [60, 1], strict=True
        ):
            values = [
                scale
                * statistics.median(
                    r[field] for r in windows if r["policy"] == policy and r["stage"] == s["name"]
                )
                for s in CFG["stages"][:3]
            ]
            ax.plot(rates_per_min, values, marker=marker, label=label, alpha=0.85)
        pending = [
            r
            for r in reqs
            if r["policy"] == policy and r["arrival"] < recovery and r["accepted"] is not None
        ]
        series = [
            statistics.median(
                sum(r["repeat"] == rep and r["finish"] > recovery + t for r in pending)
                for rep in range(CFG["repeats"])
            )
            for t in offsets
        ]
        axes[2].step(offsets, series, where="post", label=label, alpha=0.85)
    for ax in axes[:2]:
        ax.set_xlabel("Offered requests/min")
        ax.set_xticks(rates_per_min, [f"{v:.1f}" for v in rates_per_min])
    axes[0].set_ylabel("SLO-compliant completions/min")
    axes[1].set_ylabel("SLO-compliant output tokens/s")
    axes[2].set_xlabel("Seconds since offered load dropped")
    axes[2].set_ylabel("Earlier accepted requests outstanding")
    for ax in axes:
        ax.grid(axis="y", alpha=0.25)
        ax.set_ylim(bottom=-0.1)
    axes[2].legend(ncol=2, fontsize=8)
    fig.savefig(out / "goodput-and-backlog.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-trace", action="store_true")
    args = parser.parse_args()
    if args.check_trace:
        _, _, _, _, metrics = trace_data(args.path)
        print(f"Checked {args.path.name}: {metrics}", flush=True)
    else:
        build(args.path, args.output or args.path)
