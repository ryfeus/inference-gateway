"""Compare individual hardware tails with predictions and log each replay locally."""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
from dispatch_cases import WORKLOADS
from fleet_calibration import rows
from matplotlib.lines import Line2D

INK = "#182F46"
ORANGE = "#BC4B16"
TEAL = "#007565"


def plot(dest):
    labels = {
        "early": "15 ms early",
        "tie": "Simultaneous",
        "late": "15 ms late",
        "omit": "Omitted",
    }
    fig, axes = plt.subplots(1, 2, figsize=(11.8, 4.9), sharey=True)
    fig.subplots_adjust(left=0.08, right=0.975, top=0.73, bottom=0.18, wspace=0.11)
    fig.text(
        0.08,
        0.925,
        "How the 4K registration changes decision latency",
        fontsize=18,
        weight="bold",
        color=INK,
    )
    for ax, workload, title in zip(
        axes, WORKLOADS, ["Handoff   /   2 states", "Verification   /   12 states"], strict=True
    ):
        ax.set_title(title, color=INK, fontsize=12, loc="left", pad=12, weight="bold")
        for x, c in enumerate(labels):
            trials = rows(dest / "comparisons.csv", workload=workload, condition=c)
            for offset, step, marker, color in [
                (-0.24, "phase12", "s", ORANGE),
                (0.24, "calibrated", "D", TEAL),
            ]:
                (ms,) = {float(r["simulated_p95_ms"]) for r in trials if r["step"] == step}
                ax.scatter(x + offset, ms, s=40, marker=marker, color=color, zorder=3)
            values = sorted(float(r["measured_p95_ms"]) for r in trials if r["step"] == "phase12")
            ax.scatter([x - 0.082, x, x + 0.082], values, s=36, color=INK, zorder=4)
        ax.set(ylim=(0, 1040), xlim=(-0.51, 3.51))
        ax.set_xticks(range(4), labels.values())
        ax.set_yticks(range(0, 1001, 200))
        ax.spines[:].set_visible(False)
        ax.grid(axis="y", alpha=0.28)
        ax.axhline(500, color=INK, lw=1, ls="--", alpha=0.65)
        ax.tick_params(length=0, pad=8, labelcolor=INK, labelsize=10)
    axes[0].set_ylabel("Completed decision p95 (ms)", color=INK, labelpad=9)
    handles = [
        Line2D([], [], color=color, marker=m, ls=ls, label=label)
        for label, color, m, ls in [
            ("Measured on L4 · three repeats", INK, "o", ""),
            ("Phase 12", ORANGE, "s", ""),
            ("Calibrated", TEAL, "D", ""),
            ("Urgent deadline", INK, "", "--"),
        ]
    ]
    fig.legend(
        handles=handles,
        ncols=4,
        frameon=False,
        loc="upper left",
        bbox_to_anchor=(0.067, 0.904),
        labelcolor=INK,
    )
    fig.text(
        0.08,
        0.046,
        "The holdout uses early and late releases. Latency starts at scheduled release.",
        color=INK,
        fontsize=10,
    )
    fig.savefig(dest / "decision-tail.png", dpi=140)
    plt.close(fig)


def track(dest, tracking):
    import mlflow

    tracking = tracking.resolve()
    tracking.mkdir(exist_ok=True, parents=True)
    mlflow.set_tracking_uri("sqlite:///" + str(tracking / "mlflow.db"))
    name = "phase13-decision-tail"
    if mlflow.get_experiment_by_name(name):
        raise ValueError("Use a fresh tracking directory")
    mlflow.create_experiment(name, artifact_location=(tracking / "artifacts").as_uri())
    mlflow.set_experiment(name)
    for run in rows(dest / "runs.csv"):
        keys = {k: run[k] for k in ("workload", "condition", "repeat")}
        with mlflow.start_run(run_name="-".join(keys.values())):
            mlflow.log_params({**keys, "rank_offer": run["rank_offer"]})
            mlflow.log_metrics(
                {k: float(v) for k, v in run.items() if k not in keys and k != "rank_offer" and v}
            )
            for r in rows(dest / "comparisons.csv", **keys):
                mlflow.log_metrics(
                    {
                        r["step"] + "." + k: float(v)
                        for k, v in r.items()
                        if k not in keys and k != "step"
                    }
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    plot(args.dest)
    if args.tracking:
        track(args.dest, args.tracking)
