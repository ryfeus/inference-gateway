"""Reduce paired finite mixed-class experiments and check all required evidence."""

import argparse
import csv
import json
import statistics
import tempfile
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

from prefill_report import summarize_repeat, write_csv
from report import percentile, track
from scheduling import CFG, CLASSES


def read(path):
    return json.loads(path.read_text())


def fairness(values):
    return sum(values) ** 2 / (len(values) * sum(v * v for v in values))


def aggregate(rows, keys, columns, sum_fields=()):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in keys)].append(row)
    result = []
    for group, subset in groups.items():
        if len(subset) != CFG["repeats"]:
            raise ValueError(f"Incomplete comparison for {group}")
        row = dict(zip(keys, group, strict=True))
        row["repeats"] = len(subset)
        for k in columns:
            row[k] = (sum if k in sum_fields else statistics.median)(r[k] for r in subset)
        result.append(row)
    return result


def plot(out, rows):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import Normalize

    labels = [
        "Native FCFS",
        "Native priority",
        "Native longest prefix",
        "Gateway FIFO",
        "Gateway shortest prefill",
        "Gateway deadline",
        "Gateway fair + aging",
    ]
    lookup = {(r["policy"], r["kind"]): r for r in rows}
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.7), layout="constrained", sharey=True)
    for ax, field, title, cmap in zip(
        axes,
        ["ttft_p95_s", "starved"],
        ["p95 time to first token (s)", "Requests waiting over 30 s (of 18)"],
        ["Blues", "Oranges"],
        strict=True,
    ):
        data = [[lookup[policy, k][field] for k in CLASSES] for policy in CFG["policies"]]
        norm = Normalize(vmin=0, vmax=18 if field == "starved" else max(map(max, data)))
        img = ax.imshow(data, cmap=cmap, norm=norm, aspect="auto")
        for y, values in enumerate(data):
            for x, value in enumerate(values):
                red, green, blue, _ = img.cmap(norm(value))
                dark = 0.2126 * red + 0.7152 * green + 0.0722 * blue < 0.52
                ax.text(
                    x,
                    y,
                    f"{value:.0f}" if field == "starved" else f"{value:.1f}",
                    ha="center",
                    va="center",
                    color="white" if dark else "#15202a",
                )
        ax.set_xticks(
            range(4), ["Routing", "Interactive", "Background", "Offline"], rotation=24, ha="right"
        )
        ax.set_yticks(range(len(labels)), labels)
        ax.tick_params(length=0, pad=5)
        ax.set_title(title, pad=9)
        ax.spines[:].set_visible(False)
    fig.savefig(out / "latency-and-starvation.png", dpi=160)
    plt.close(fig)


def summarize(archive, out):
    out.mkdir(parents=True, exist_ok=True)
    paired = {}
    requests = []
    classes = []
    policies = []
    for policy in CFG["policies"]:
        for rep in range(CFG["repeats"]):
            d = archive / f"{policy}-r{rep}"
            trace = read(d / "trace.json")
            rows = trace["requests"]
            if trace["policy"] != policy or trace["repeat"] != rep or len(rows) != 24:
                raise ValueError(f"Incomplete {d.name}")
            signatures = [
                (r["seq"], r["sha256"], r["arrival"], r["kind"], r["output"], r["expected_cached"])
                for r in rows
            ]
            if signatures != paired.setdefault(rep, signatures):
                raise ValueError("Unpaired workload trace")
            queue = read(d / "queue-samples.json")
            health_rtt = read(d / "health-rtt-ms.json")
            by_kind = defaultdict(list)
            efficiencies = []
            for r in rows:
                kind = r["kind"]
                spec = CLASSES[kind]
                raw = read(d / f"stream-{r['seq']:02d}.json")
                events = [e for e in raw["events"] if e["ids"]]
                if not (
                    raw["ok"]
                    and sum(len(e["ids"]) for e in events) == spec["output"]
                    and raw["usage"]["prompt_tokens"] == spec["input"]
                ):
                    raise ValueError(f"Invalid stream in {d.name}")
                gaps = [
                    b["ms"] - a["ms"]
                    for a, b in pairwise(events)
                    if len(b["ids"]) == len(a["ids"]) == 1
                ]
                ttft = r["first_s"] - r["arrival"]
                latency = r["finish_s"] - r["arrival"]
                pred = (
                    r["predicted_queue_s"]
                    + r["prefill_s"]
                    + r["warm_delta_s"]
                    + r["predicted_selection_s"]
                )
                if not r["arrival"] <= r["dispatch_s"] <= r["first_s"] <= r["finish_s"]:
                    raise ValueError("Invalid timestamps")
                detail = dict(
                    policy=policy,
                    repeat=rep,
                    seq=r["seq"],
                    kind=kind,
                    sha256=r["sha256"],
                    arrival_s=r["arrival"],
                    dispatch_s=r["dispatch_s"],
                    first_s=r["first_s"],
                    finish_s=r["finish_s"],
                    ttft_s=ttft,
                    e2e_s=latency,
                    admission_s=r["dispatch_s"] - r["arrival"],
                    isolated_s=r["isolated_s"],
                    efficiency=r["isolated_s"] / latency,
                    expected_cached=r["expected_cached"],
                    cached=r["cached"],
                    input=r["input"],
                    output=r["output"],
                    deadline_miss=int(ttft > spec["deadline_s"]),
                    starved=int(ttft > CFG["starvation_s"]),
                    overtaken=sum(
                        x["seq"] > r["seq"] and x["first_s"] < r["first_s"] for x in rows
                    ),
                    predicted_ttft_s=pred,
                    predicted_queue_s=r["predicted_queue_s"],
                    prefill_s=r["prefill_s"],
                    warm_delta_s=r["warm_delta_s"],
                    selection_us=r["selection_s"] * 1e6,
                    predicted_selection_s=r["predicted_selection_s"],
                    prediction_error_s=pred - ttft,
                    tbt_p95_ms=percentile(gaps, 0.95),
                    longest_gap_ms=max(b["ms"] - a["ms"] for a, b in pairwise(events)),
                )
                requests.append(detail)
                by_kind[kind].append(detail)
            for kind in CLASSES:
                rs = by_kind[kind]
                if len(rs) != 6:
                    raise ValueError(f"Missing class {kind}")

                def vals(k, records=rs):
                    return [r[k] for r in records]

                efficiency = statistics.median(vals("efficiency"))
                efficiencies.append(efficiency)
                classes.append(
                    dict(
                        policy=policy,
                        kind=kind,
                        repeat=rep,
                        requests=len(rs),
                        ttft_p50_s=percentile(vals("ttft_s"), 0.5),
                        ttft_p95_s=percentile(vals("ttft_s"), 0.95),
                        ttft_max_s=max(vals("ttft_s")),
                        e2e_p95_s=percentile(vals("e2e_s"), 0.95),
                        admission_p95_s=percentile(vals("admission_s"), 0.95),
                        stream_tbt_p95_ms=statistics.median(vals("tbt_p95_ms")),
                        max_gap_ms=max(vals("longest_gap_ms")),
                        efficiency=efficiency,
                        deadline_misses=sum(vals("deadline_miss")),
                        starved=sum(vals("starved")),
                        max_overtakes=max(vals("overtaken")),
                        cached_tokens=sum(vals("cached")),
                        input_tokens=sum(vals("input")),
                        cache_hit_pct=100 * sum(vals("cached")) / sum(vals("input")),
                        output_tps=sum(vals("output")) / trace["elapsed_s"],
                        prediction_mae_s=statistics.mean(
                            abs(v) for v in vals("prediction_error_s")
                        ),
                    )
                )
            subset = [r for rs in by_kind.values() for r in rs]
            policies.append(
                dict(
                    policy=policy,
                    repeat=rep,
                    requests=len(subset),
                    jain=fairness(efficiencies),
                    worst_efficiency=min(efficiencies),
                    health_rtt_p50_ms=statistics.median(health_rtt),
                    elapsed_s=trace["elapsed_s"],
                    output_tps=sum(r["output"] for r in rows) / trace["elapsed_s"],
                    deadline_misses=sum(r["deadline_miss"] for r in subset),
                    starved=sum(r["starved"] for r in subset),
                    max_ttft_s=max(r["ttft_s"] for r in subset),
                    max_arrival_lag_ms=1000
                    * max(r["observed_arrival_s"] - r["arrival"] for r in rows),
                    cache_hit_pct=100
                    * sum(r["cached"] for r in rows)
                    / sum(r["input"] for r in rows),
                    preemptions=trace["preemptions"],
                    engine_hits=trace["hits"],
                    api_hits=sum(r["cached"] for r in rows),
                    computed=trace["computed"],
                    external=trace["external"],
                    max_engine_waiting=max(p["engine_waiting"] for p in queue),
                    max_admission_waiting=max(p["admission_waiting"] for p in queue),
                    prediction_mae_s=statistics.mean(abs(r["prediction_error_s"]) for r in subset),
                    prediction_bias_s=statistics.mean(r["prediction_error_s"] for r in subset),
                )
            )

    def reduce(rows, keys, sums):
        cols = [k for k in rows[0] if k not in (*keys, "repeat")]
        return aggregate(rows, keys, cols, sums)

    class_summary = reduce(
        classes,
        ("policy", "kind"),
        {"requests", "starved", "deadline_misses", "cached_tokens", "input_tokens"},
    )
    policy_summary = reduce(
        policies,
        ("policy",),
        {
            "requests",
            "starved",
            "deadline_misses",
            "preemptions",
            "engine_hits",
            "api_hits",
            "computed",
            "external",
        },
    )
    write_csv(out / "calibration.csv", read(archive / "calibration.json"))
    plot(out, class_summary)
    for name, records in [
        ("requests", requests),
        ("class-repeats", classes),
        ("policy-repeats", policies),
        ("classes", class_summary),
        ("policies", policy_summary),
    ]:
        write_csv(out / f"{name}.csv", records)
    mode = "chunked-b2048-s8"
    engine = dict(chunked=True, budget=2048, slots=8)
    with Path("results/2026-12-09-l4-prefill/summary.csv").open() as f:
        old = next(
            row for row in csv.DictReader(f) if row["mode"] == mode and row["incumbents"] == "4"
        )
    baseline = [summarize_repeat(archive / mode, engine, 4, rep) for rep in range(3)]
    keys = ["burst_ttft_p95_ms", "mixed_p95_ms", "quiet_p95_ms", "solo_ttft_p95_ms"]
    write_csv(
        out / "baseline.csv",
        [
            dict(metric=k, phase3=float(old[k]), replay=statistics.median(r[k] for r in baseline))
            for k in keys
        ],
    )
    print(
        f"{len(requests)} completed requests, {len(policies)} traces, "
        f"{len(class_summary)} policy/class pairs.",
        flush=True,
    )


def track_trials(archive):
    # Rebuild from verified tables so rerunning a report never duplicates a trace.
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        dest = Path(tmp)
        with (archive / "policy-repeats.csv").open() as f:
            for row in csv.DictReader(f):
                policy = row["policy"]
                rep = int(row["repeat"])
                settings = read(archive / f"settings-{policy}.json")
                parameters = {**settings, "repeat": rep, "admission": policy, "trace_requests": 24}
                numeric = {k: float(v) for k, v in row.items() if k not in ("policy", "repeat")}
                track(dest, f"phase4-{policy}-r{rep}", numeric, parameters)
        (dest / "mlflow.db").replace(archive / "mlflow.db")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    summarize(args.archive, args.output or args.archive)
    if args.output is None:
        track_trials(args.archive)
