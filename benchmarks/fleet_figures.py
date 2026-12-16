"""Plot simulated outcomes and log one local MLflow run per paired comparison cell."""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
from fleet_calibration import rows
from matplotlib.ticker import PercentFormatter

INK = "#172F46"
BLUE = "#315E86"
TEAL = "#00796B"
ORANGE = "#B0441E"


def plot(dest):
    data = rows(dest / "policies.csv")
    fig, axs = plt.subplots(2, 2, figsize=(12.6, 8.3), layout="constrained")
    fig.suptitle("Simulated service on four L4 workers", fontsize=18, color=INK, fontweight="bold")
    strategies = {
        "round_robin": "Round robin",
        "fewest": "Fewest requests",
        "least_work": "Least work",
        "locality": "Cache first",
        "priority": "Priority",
        "predicted": "Predicted finish",
        "replicate": "With replicas",
    }
    for ax, track, title, color in [
        (axs[0, 0], "gen", "Generation meeting both deadlines", BLUE),
        (axs[0, 1], "dec", "Correct decisions on time", TEAL),
    ]:
        subset = {r["policy"]: r for r in data if r["scenario"] == "base" and r["track"] == track}
        for i, k in enumerate(strategies):
            r = subset[k]
            a, lo, hi = (
                100 * float(r[name])
                for name in ("pooled_attainment", "attainment_min", "attainment_max")
            )
            ax.hlines(i, lo, hi, color=color, lw=3, alpha=0.65)
            ax.scatter(a, i, color=color, s=45, zorder=3)
            ax.text(hi + 2, i, f"{a:.1f}%", va="center", fontsize=9, color=INK)
        ax.set_yticks(range(len(strategies)), strategies.values())
        ax.set_ylim(len(strategies) - 0.5, -0.5)
        ax.set_xlim((65, 116) if track == "gen" else (36, 83))
        ax.set_xticks([70, 80, 90, 100] if track == "gen" else [40, 50, 60, 70])
        ax.xaxis.set_major_formatter(PercentFormatter(100))
        ax.set_xlabel("Share of offers · dots pool three traces, lines span their range")
        ax.set_title(title, loc="left", color=INK, pad=12)
    ax = axs[1, 0]
    scenarios = {"unique": "All unique", "base": "Base", "hot": "Shared", "heavier": "2× load"}
    for i, (key, label, color) in enumerate(
        [("priority", "Priority", BLUE), ("split_2", "2 encoders + 2 question workers", TEAL)]
    ):
        scores = [
            100
            * float(
                next(
                    r["pooled_attainment"]
                    for r in data
                    if r["track"] == "dec" and r["scenario"] == s and r["policy"] == key
                )
            )
            for s in scenarios
        ]
        b = ax.bar(
            [x + (i - 0.5) * 0.38 for x in range(len(scenarios))],
            scores,
            width=0.36,
            color=color,
            label=label,
        )
        ax.bar_label(b, fmt="%.0f%%", fontsize=9, padding=3)
    ax.set_xticks(range(len(scenarios)), scenarios.values())
    ax.set_ylim(0, 100)
    ax.yaxis.set_major_formatter(PercentFormatter(100))
    ax.legend(loc="upper center", ncols=2, frameon=False, fontsize=9)
    ax.set_title("Decision attainment depends on state reuse", color=INK, loc="left", pad=12)
    ax = axs[1, 1]
    audit = rows(dest / "validation.csv")
    check = [r for r in audit if r["unit"] == "pct"]
    vals = [float(r["median"]) for r in check]
    bars = ax.barh(
        range(len(vals)), vals, height=0.57, color=[BLUE if v <= 20 else ORANGE for v in vals]
    )
    ax.set_yticks(
        range(len(vals)),
        ["Generation rate", "Generation p95", "Decision rate", "Decision p95", "Blocking time"],
    )
    ax.invert_yaxis()
    ax.bar_label(bars, fmt="%.1f%%", fontsize=9, padding=5)
    ax.axvline(20, color=INK, ls="--", lw=1)
    ax.text(21, 0.15, "20% target", color=INK, fontsize=9)
    ax.set_xlim(0, 64)
    ax.xaxis.set_major_formatter(PercentFormatter(100))
    ax.set_xlabel("Median absolute error against single-L4 holdouts")
    ax.set_title("Decision tail latency missed the target", color=INK, loc="left", pad=12)
    for ax in axs.flat:
        ax.spines[:].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y" if ax is axs[1, 0] else "x", alpha=0.25)
        ax.tick_params(length=0, pad=6, labelcolor=INK)
    fig.savefig(dest / "simulated-fleet.png", dpi=135)
    plt.close(fig)


def track(dest, tracking):
    import mlflow

    tracking = tracking.resolve()
    tracking.mkdir(exist_ok=True, parents=True)
    mlflow.set_tracking_uri("sqlite:///" + str(tracking / "mlflow.db"))
    name = "phase12-simulation"
    if mlflow.get_experiment_by_name(name):
        raise ValueError("Use a new tracking directory")
    mlflow.create_experiment(name, artifact_location=(tracking / "artifacts").as_uri())
    mlflow.set_experiment(name)
    for r in rows(dest / "policies.csv"):
        params = {k: r[k] for k in ("track", "experiment", "scenario", "policy", "simulated")}
        with mlflow.start_run(run_name="-".join(list(params.values())[:-1])):
            mlflow.log_params(params)
            mlflow.log_metrics({k: float(v) for k, v in r.items() if k not in params and v})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    plot(args.dest)
    if args.tracking:
        track(args.dest, args.tracking)
