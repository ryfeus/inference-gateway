"""Plot the portable Phase 10 tables with no AWS or GPU dependencies."""

import argparse
import csv
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt

BLUE = "#304E75"
TEAL = "#007E75"
RUST = "#BF5229"
PLUM = "#754F8D"


def table(root, name):
    with (root / f"{name}.csv").open() as f:
        return list(csv.DictReader(f))


def plot(root):
    fig = plt.figure(figsize=(12, 8.4), layout="constrained")
    grid = fig.add_gridspec(2, 2, height_ratios=[1, 1.07])
    reuse, goodput = [fig.add_subplot(grid[0, i]) for i in range(2)]
    rows = table(root, "pressure")
    for mode, name, color, marker in [
        ("bf16", "vLLM BF16", BLUE, "s"),
        ("radix", "SGLang GPU", TEAL, "o"),
        ("hicache", "SGLang HiCache", RUST, "^"),
    ]:
        subset = [r for r in rows if r["mode"] == mode]
        for ax, key in [(reuse, "reuse_pct"), (goodput, "goodput")]:
            ax.plot(
                range(len(subset)),
                [float(r[key]) for r in subset],
                marker=marker,
                lw=2,
                label=name,
                color=color,
            )
            ax.set_xticks(range(len(subset)), [r["prefixes"] for r in subset])
            ax.set_xlabel("Active prefixes in trace order")
    reuse.set_title("Prefix tokens reused on GPU or host", loc="left")
    reuse.set_ylabel("Share of shared tokens (%)")
    reuse.set_ylim(-3, 104)
    goodput.set_title("Correct answers delivered within 150 ms", loc="left")
    goodput.set_ylabel("On-time correct answers/s")
    goodput.set_ylim(bottom=0)
    reuse.legend(fontsize=9, frameon=False, ncols=3, loc="lower center")

    sub = grid[1, 0].subgridspec(2, 1)
    gap, arrival = [fig.add_subplot(sub[i, 0]) for i in range(2)]
    data = table(root, "prefill")
    for ax, key, title, unit in [
        (gap, "mixed_p95_ms", "Existing streams · p95 token gap (ms)", 1),
        (arrival, "burst_ttft_p95_ms", "New arrivals · p95 first token (s)", 1000),
    ]:
        values = []
        for mode in ("vllm", "separate", "mixed"):
            values.append(median(float(r[key]) for r in data if r["mode"] == mode) / unit)
        bars = ax.barh(range(3), values, color=[BLUE, PLUM, TEAL], height=0.62)
        ax.bar_label(bars, fmt="%.1f" if unit == 1 else "%.2f", padding=4)
        ax.set_yticks(range(3), ["vLLM", "SGLang separate", "SGLang mixed"])
        ax.invert_yaxis()
        ax.set_xlim(0, max(values) * 1.28)
        ax.set_title(title, loc="left")
        ax.set_xticks([])
        ax.spines[:].set_visible(False)
    for ax in (reuse, goodput):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.2)

    heat = fig.add_subplot(grid[1, 1])
    service = table(root, "classes")
    cells = [
        [float(r["p95_s"]) for r in service if r["mode"] == mode and r["kind"] != "all"]
        for mode in ("native-prefix", "lpm", "native-priority", "priority")
    ]
    peak = max(map(max, cells))
    heat.imshow(cells, cmap="Blues", vmin=0, vmax=peak, aspect="auto")
    heat.set_xticks(range(4), ["Routing", "Interactive", "Background", "Offline"], fontsize=9)
    heat.set_yticks(range(4), ["vLLM prefix", "SGLang LPM", "vLLM priority", "SGLang priority"])
    heat.tick_params(length=0)
    heat.spines[:].set_visible(False)
    for i, row in enumerate(cells):
        for j, v in enumerate(row):
            heat.text(
                j,
                i,
                f"{v:.1f}",
                ha="center",
                va="center",
                color="white" if v > peak * 0.62 else "#112A43",
            )
    heat.set_title("Service classes · p95 first token (s)", loc="left")
    heat.set_xlabel("Median of three repeats, six arrivals per class in each")
    fig.suptitle("Qwen3-4B-Instruct-2507 on one L4 per trial", fontsize=16)
    fig.savefig(root / "sglang-comparison.png", dpi=150)
    plt.close(fig)


def track(root, tracking):
    import mlflow

    tracking = tracking.resolve()
    tracking.mkdir(exist_ok=True, parents=True)
    mlflow.set_tracking_uri("sqlite:///" + str(tracking / "mlflow.db"))
    name = "phase10-sglang"
    if mlflow.get_experiment_by_name(name) is None:
        mlflow.create_experiment(name, artifact_location=(tracking / "artifacts").as_uri())
    mlflow.set_experiment(name)
    for group in ("pressure", "prefill", "scheduling"):
        for row in table(root, group):
            params = {k: row[k] for k in ("mode", "phase", "repeat", "prefixes") if k in row}
            with mlflow.start_run(run_name="-".join([group, *params.values()])):
                mlflow.log_params({"experiment": group, **params})
                mlflow.log_metrics({k: float(v) for k, v in row.items() if k not in params and v})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    plot(args.results)
    if args.tracking:
        track(args.results, args.tracking)
