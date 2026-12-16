"""Replot the Phase 11 paired trials. Optionally log one MLflow run per pass."""

import argparse
import csv
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch


def plot(root):
    with (root / "summary.csv").open() as f:
        data = {(r["engine"], r["width"], r["route"]): r for r in csv.DictReader(f)}
    engines = {"native": "Native decision", "state": "Registered state", "chat": "Streamed chat"}
    colors = {"direct": "#314b70", "gateway": "#058078"}
    fig, axes = plt.subplots(2, 3, figsize=(11.6, 6.8), sharex=True)
    for i, (engine, label) in enumerate(engines.items()):
        top, bottom = axes[:, i]
        top.set_title(label, loc="left", weight="bold", fontsize=12, pad=14)
        for route, offset in (("direct", -0.19), ("gateway", 0.19)):
            groups = [data[engine, str(w), route] for w in (1, 4, 24)]
            x = [j + offset for j in range(3)]
            values = [float(r["correct_on_time_pct"]) for r in groups]
            refused = [float(r["rejected_pct"]) for r in groups]
            bars = top.bar(x, values, width=0.34, color=colors[route])
            top.bar_label(
                bars, labels=[str(r["correct_on_time"]) for r in groups], fontsize=9, padding=3
            )
            bars = bottom.bar(x, refused, width=0.34, color=colors[route])
            bottom.bar_label(
                bars, labels=[f"{p:.0f}%" if p else "0" for p in refused], fontsize=9, padding=3
            )
        bottom.set_xticks(range(3), ["1", "4", "24"])
        bottom.set_xlabel("Requests per wave")
        for ax in (top, bottom):
            ax.spines[["top", "right", "left"]].set_visible(False)
            ax.tick_params(length=0, pad=6)
            ax.set_ylim(0, 114)
            ax.set_yticks([0, 25, 50, 75, 100])
            ax.set_axisbelow(True)
            ax.grid(axis="y", alpha=0.17)
            if i:
                ax.tick_params(labelleft=False)
    axes[0, 0].set_ylabel("Correct and on time (%)")
    axes[1, 0].set_ylabel("HTTP 429 or 503 (%)")
    fig.text(0.07, 0.945, "Delivery and overload on one NVIDIA L4", fontsize=17, weight="bold")
    fig.text(
        0.07,
        0.90,
        "96 offers per bar over two passes. Top labels count correct answers on time.",
        fontsize=10,
    )
    fig.legend(
        handles=[Patch(color=color, label=name.title()) for name, color in colors.items()],
        loc="upper right",
        bbox_to_anchor=(0.98, 0.995),
        ncols=2,
        frameon=False,
    )
    fig.subplots_adjust(top=0.79, bottom=0.10, left=0.08, right=0.98, wspace=0.12, hspace=0.19)
    fig.savefig(root / "gateway.png", dpi=160)
    plt.close(fig)


def track(results, root):
    import mlflow

    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri("sqlite:///" + str(root / "mlflow.db"))
    name = "phase11-gateway"
    if mlflow.get_experiment_by_name(name) is None:
        mlflow.create_experiment(name, artifact_location=(root / "artifacts").as_uri())
    mlflow.set_experiment(name)
    with (results / "runs.csv").open() as f:
        for row in csv.DictReader(f):
            params = {k: row[k] for k in ("engine", "width", "route", "repeat")}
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
