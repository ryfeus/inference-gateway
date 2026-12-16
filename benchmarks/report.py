"""Summarize native service and client-side timings from the retained traces."""

import csv
import json
import os
import statistics
from datetime import UTC, datetime
from pathlib import Path


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    at = fraction * (len(ordered) - 1)
    i = int(at)
    return ordered[i] + (ordered[min(i + 1, len(ordered) - 1)] - ordered[i]) * (at - i)


def histogram(directory, metric):
    def totals(phase, suffix):
        lines = (directory / f"metrics-{phase}.prom").read_text().splitlines()
        return sum(
            float(line.split()[1])
            for line in lines
            if line.split("{")[0].split(" ")[0] == f"vllm:{metric}_{suffix}"
        )

    diff = totals("after", "count") - totals("before", "count")
    return (totals("after", "sum") - totals("before", "sum")) * 1000 / diff if diff > 0 else None


def gpu_samples(directory, meta):
    samples = []
    with (directory.parent / "gpu.csv").open() as file:
        for row in csv.reader(file):
            try:
                ts = datetime.strptime(row[0], "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=UTC)
                if meta["start_unix"] <= ts.timestamp() <= meta["end_unix"]:
                    samples.append((float(row[1]), float(row[2])))
            except (ValueError, IndexError):
                continue
    return {
        "gpu_samples": len(samples),
        "gpu_utilization_pct_mean": statistics.mean(x[0] for x in samples) if samples else None,
        "gpu_memory_mib_peak": max((x[1] for x in samples), default=None),
    }


def summarize(directory):
    meta = json.loads((directory / "group.json").read_text())
    raw = [json.loads(line) for line in (directory / "requests.jsonl").read_text().splitlines()]
    rows = [r for r in raw if r["ok"]]
    gaps = [
        b["ms"] - a["ms"]
        for row in rows
        for a, b in zip(row["events"], row["events"][1:], strict=False)
        if len(b["ids"]) == 1
    ]
    summary = {**meta, "successes": len(rows), "failures": len(raw) - len(rows)}
    for source, key in [
        ("latency_ms", "e2e_ms"),
        ("ttft_ms", "ttft_ms"),
        ("decode_tps", "decode_tps"),
        ("tokenizer_content_ms", "tokenizer_content_ms"),
    ]:
        vals = [r[source] for r in rows if source in r]
        for quantile in [50, 95]:
            summary[f"{key}_p{quantile}"] = percentile(vals, quantile / 100)
    for side, field in [("input", "prompt_tokens"), ("output", "completion_tokens")]:
        summary[f"{side}_tps"] = sum(r["usage"][field] for r in rows) / meta["elapsed_s"]
    summary["client_single_token_gap_ms_p50"] = percentile(gaps, 0.5)
    summary["engine_itl_ms_mean"] = histogram(directory, "inter_token_latency_seconds")
    summary["engine_prefill_ms_mean"] = histogram(directory, "request_prefill_time_seconds")
    summary["engine_queue_ms_mean"] = histogram(directory, "request_queue_time_seconds")
    summary.update(gpu_samples(directory, meta))
    return summary


def track(out, name, metrics, parameters):
    import mlflow

    mlflow.set_tracking_uri("sqlite:///" + str((out / "mlflow.db").resolve()))
    mlflow.set_experiment("single-gpu-inference")
    with mlflow.start_run(run_name=name):
        mlflow.log_params(parameters)
        if uri := os.environ.get("ARTIFACT_URI"):
            mlflow.set_tag("lab.artifact_uri", uri)
        for key in ["RUN_ID", "VLLM_IMAGE"]:
            if key in os.environ:
                mlflow.set_tag("lab." + key.lower(), os.environ[key])
        mlflow.log_metrics({k: v for k, v in metrics.items() if isinstance(v, (int, float))})


def pairs(rows):
    matched = {}
    for row in rows:
        if row["ok"] and not row["warmup"]:
            matched.setdefault(row["pair"], {})[row["route"]] = row
    complete = [p for p in matched.values() if set(p) == {"direct", "gateway"}]
    fields = (
        ["latency_ms", "ttft_ms"]
        if complete and "ttft_ms" in complete[0]["direct"]
        else ["latency_ms"]
    )
    result = {"pairs": len(complete)}
    for field in fields:
        for route in ["direct", "gateway"]:
            result[f"{route}_{field}_median"] = percentile([p[route][field] for p in complete], 0.5)
        result[f"paired_delta_{field}_median"] = percentile(
            [p["gateway"][field] - p["direct"][field] for p in complete], 0.5
        )
    return result


def render(out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = [summarize(p.parent) for p in sorted(out.glob("*/group.json"))]
    if rows:
        with (out / "summary.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        fig, axes = plt.subplots(1, 3, figsize=(12, 4), layout="constrained")
        for length in sorted({r["prompt_words"] for r in rows}):
            chosen = [r for r in rows if r["workload"] == "fixed" and r["prompt_words"] == length]
            for ax, (metric, label) in zip(
                axes,
                [
                    ("ttft_ms_p95", "p95 first token (ms)"),
                    ("engine_itl_ms_mean", "Mean engine inter-token time (ms)"),
                    ("decode_tps_p50", "Median per-request decode (tok/s)"),
                ],
                strict=True,
            ):
                points = []
                for c in sorted({r["concurrency"] for r in chosen}):
                    group = [r for r in chosen if r["concurrency"] == c and r[metric] is not None]
                    if group:
                        points.append(
                            (
                                statistics.median(r["output_tps"] for r in group),
                                statistics.median(r[metric] for r in group),
                                c,
                            )
                        )
                ax.plot(
                    [p[0] for p in points],
                    [p[1] for p in points],
                    marker="o",
                    label=f"{length} words",
                )
                for x, y, c in points:
                    ax.annotate(f" {c}", (x, y), fontsize=8)
                ax.set(xlabel="Aggregate output (tok/s)", ylabel=label)
                ax.grid(alpha=0.2)
        axes[0].legend()
        fig.savefig(out / "throughput-latency.png", dpi=160)
        plt.close(fig)
    comparisons = {
        p.stem: pairs(json.loads(p.read_text())) for p in sorted(out.glob("paired-*.json"))
    }
    (out / "gateway-overhead.json").write_text(json.dumps(comparisons, indent=2) + "\n")


if __name__ == "__main__":
    import sys

    render(Path(sys.argv[1]))
