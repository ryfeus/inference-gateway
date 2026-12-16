"""Plot measured turnover and tier latency from Phase 2B CSVs."""

import argparse
import csv
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt
from pressure_cases import CFG, CURRENT

COLORS = ["#365476", "#018376", "#cd582c", "#805893"]


def table(root, name):
    with (root / f"{name}.csv").open() as f:
        return list(csv.DictReader(f))


def plot(root):
    fig = plt.figure(figsize=(12.3, 8.1), layout="constrained")
    grid = fig.add_gridspec(2, 6)
    a, evictions, b = [fig.add_subplot(grid[0, i : i + 2]) for i in (0, 2, 4)]
    c, d = [fig.add_subplot(grid[1, i : i + 3]) for i in (0, 3)]
    rows = table(root, "pressure")
    for i, mode in enumerate(CURRENT):
        selected = [r for r in rows if r["mode"] == mode]
        label = ["Cache off", "BF16 KV", "FP8 KV"][i]
        for ax, key in [(a, "hit_pct"), (evictions, "reusable_evictions"), (b, "goodput")]:
            ax.plot(
                [int(r["phase"]) for r in selected],
                [float(r[key]) / (int(r["offers"]) if ax is evictions else 1) for r in selected],
                color=COLORS[i],
                marker=["s", "o", "^"][i],
                lw=2,
                label=label,
            )
            ax.set_xticks(range(len(CFG["working_sets"])), [str(v) for v in CFG["working_sets"]])
            ax.set_xlabel("Active prefixes in trace order")
    a.set_title("Prefix reuse", loc="left")
    a.set_ylabel("Shared prefix tokens reused (%)")
    a.set_ylim(-3, 105)
    evictions.set_title("Cache turnover", loc="left")
    evictions.set_ylabel("Reusable blocks evicted per offer")
    evictions.set_ylim(bottom=0)
    b.set_title("Answers within 150 ms", loc="left")
    b.set_ylabel("Correct on-time answers/s")
    b.set_ylim(bottom=0)
    for ax, name, labels, metric in [
        (
            c,
            "connector",
            [("old-off", "Recompute"), ("old-native", "GPU"), ("lmcache", "Host RAM")],
            "ttft_ms",
        ),
        (
            d,
            "tiers",
            [("full", "Recompute"), ("gpu", "GPU"), ("ram", "Pinned RAM"), ("nvme", "NVMe")],
            "total_ms",
        ),
    ]:
        dataset = table(root, name)
        for j, (mode, label) in enumerate(labels):
            selected = [
                r
                for r in dataset
                if r["mode"] == mode
                and (
                    name == "tiers"
                    or r["stage"] == ("resident" if mode == "old-native" else "restore")
                )
            ]
            if not selected:
                continue
            lengths = sorted({int(r["length"]) for r in selected})
            values = [
                median(float(r[metric]) for r in selected if int(r["length"]) == x) for x in lengths
            ]
            ax.plot(
                lengths, values, marker=["s", "o", "^", "D"][j], label=label, color=COLORS[j], lw=2
            )
        ax.set_xscale("log", base=2)
        ax.set_xticks(lengths, [str(x) for x in lengths])
        ax.set_yscale("log")
        ax.set_xlabel("Shared prefix length (tokens)")
        ax.set_ylabel("Median first-token time (ms, log scale)")
    c.set_title("vLLM and LMCache over loopback HTTP", loc="left")
    d.set_title("Transformers with local BF16 snapshots", loc="left")
    for ax in (a, evictions, b, c, d):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.18, which="both")
        if ax in (evictions, c, d):
            ax.legend(frameon=False, fontsize=9, ncols=1 if ax is evictions else 2)
    fig.suptitle("Prefix caching on one NVIDIA L4", fontsize=16)
    fig.savefig(root / "cache-pressure.png", dpi=155)
    plt.close(fig)


def track(root, tracking):
    import mlflow

    tracking = tracking.resolve()
    tracking.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri("sqlite:///" + str(tracking / "mlflow.db"))
    name = "phase2b-cache-pressure"
    if mlflow.get_experiment_by_name(name) is None:
        mlflow.create_experiment(name, artifact_location=(tracking / "artifacts").as_uri())
    mlflow.set_experiment(name)
    for row in table(root, "pressure"):
        params = {key: row[key] for key in ("mode", "phase", "working_set")}
        with mlflow.start_run(run_name="-".join(params.values())):
            mlflow.log_params(params)
            mlflow.log_metrics({k: float(v) for k, v in row.items() if k not in params and v})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    plot(args.results)
    if args.tracking:
        track(args.results, args.tracking)
