"""Plot the measured Phase 7 tables and optionally record their provenance in local MLflow."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median


def table(folder, name):
    with (folder / f"{name}.csv").open() as src:
        return list(csv.DictReader(src))


def figures(folder):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    grid, anchor = table(folder, "grid"), table(folder, "anchors")
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2), layout="constrained")
    for arm, label, color in [
        ("decider", "Strands Decider", "#006859"),
        ("qwen", "Constrained Qwen", "#974225"),
    ]:
        single = sorted(
            (
                g
                for g in grid
                if g["arm"] == arm
                and g["questions"] == "4"
                and g["candidates"] == "8"
                and g["clients"] == "1"
                and g["completed"] == "1"
            ),
            key=lambda g: int(g["state_tokens"]),
        )
        axes[0].plot(
            [int(g["state_tokens"]) / 1024 for g in single],
            [float(g["p50_ms"]) / 1000 for g in single],
            "o-",
            color=color,
            label=label,
        )
        x, y, lo, hi = [], [], [], []
        for n in (1, 4, 8, 16):
            values = [
                float(g["decisions_s"])
                for g in anchor
                if g["arm"] == arm and int(g["clients"]) == n
            ]
            m = median(values)
            x.append(n)
            y.append(m)
            lo.append(m - min(values))
            hi.append(max(values) - m)
        axes[1].errorbar(x, y, yerr=[lo, hi], fmt="o-", capsize=3, color=color, label=label)
    axes[0].set(
        xlabel="State length (Ki tokens)",
        ylabel="Request latency (seconds)",
        title="One client, four questions",
        xticks=[1, 4, 8, 16],
    )
    axes[1].set(
        xlabel="Simultaneous clients",
        ylabel="Completed decisions per second",
        title="1K state, four questions",
        xticks=[1, 4, 8, 16],
    )
    for ax in axes:
        ax.grid(axis="y", alpha=0.22)
        ax.spines[["top", "right"]].set_visible(False)
        ax.set_ylim(bottom=0)
    axes[0].legend(frameon=False)
    fig.savefig(folder / "decision-serving.png", dpi=160)
    plt.close(fig)


def accuracy_figure(folder):
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    grid = table(folder, "grid")
    config = json.loads(Path("experiments/decisions.json").read_text())
    cmap = LinearSegmentedColormap.from_list("accuracy", ["#f6f3e9", "#a4cbc3", "#00544c"])
    fig, axes = plt.subplots(1, 2, figsize=(8.8, 4.2), layout="constrained")
    for ax, arm, title in zip(
        axes, ("decider", "qwen"), ("Strands Decider", "Constrained Qwen"), strict=True
    ):
        rates = []
        for size in config["state_tokens"]:
            row = []
            for k in config["candidates"]:
                cells = [
                    g
                    for g in grid
                    if g["arm"] == arm
                    and int(g["state_tokens"]) == size
                    and int(g["candidates"]) == k
                    and int(g["decisions"])
                ]
                n = sum(int(g["decisions"]) for g in cells)
                row.append(
                    sum(int(g["decisions"]) * float(g["accuracy"]) for g in cells) / n
                    if n
                    else float("nan")
                )
            rates.append(row)
        ax.imshow(rates, vmin=0, vmax=1, cmap=cmap, aspect="auto")
        for i, row in enumerate(rates):
            for j, value in enumerate(row):
                label = f"{value:.0%}" if value == value else "—"
                ax.text(
                    j,
                    i,
                    label,
                    ha="center",
                    va="center",
                    color="white" if value > 0.66 else "#152d28",
                )
        ax.set(
            title=title,
            xlabel="Candidates per question",
            xticks=range(4),
            xticklabels=config["candidates"],
            yticks=range(4),
            yticklabels=["1K", "4K", "8K", "16K"],
            ylabel="State length",
        )
        ax.tick_params(length=0)
        ax.spines[:].set_visible(False)
    fig.suptitle("Routing accuracy across completed ticket decisions")
    fig.savefig(folder / "routing-accuracy.png", dpi=160)
    plt.close(fig)


def track(folder, tracking):
    import mlflow

    tracking.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri("sqlite:///" + str((tracking / "mlflow.db").resolve()))
    experiment = "phase7-decision-models"
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(
            experiment, artifact_location=(tracking / "artifacts").resolve().as_uri()
        )
    mlflow.set_experiment(experiment)
    settings = dict(
        line.split("=", 1) for line in Path("serving/models.env").read_text().splitlines() if line
    )
    for arm in ("decider", "qwen"):
        quality = next(
            r for r in table(folder, "quality") if r["arm"] == arm and r["family"] == "all"
        )
        grid = [r for r in table(folder, "grid") if r["arm"] == arm]
        with mlflow.start_run(run_name=arm):
            mlflow.log_params(
                dict(
                    arm=arm,
                    model=settings["DEC_MODEL" if arm == "decider" else "GEN_MODEL"],
                    revision=settings["DEC_REV" if arm == "decider" else "GEN_REV"],
                    gpu="NVIDIA L4",
                    vllm_image=settings["VLLM_IMAGE"],
                    **json.loads(Path("experiments/decisions.json").read_text()),
                )
            )
            mlflow.log_metrics(
                {k: float(quality[k]) for k in ("accuracy", "brier", "ece", "confidence")}
            )
            mlflow.log_metrics(
                dict(
                    grid_offered=sum(int(r["offered"]) for r in grid),
                    grid_completed=sum(int(r["completed"]) for r in grid),
                )
            )
            for path in sorted(folder.glob("*.csv")):
                mlflow.log_artifact(str(path))
            for path in sorted(folder.glob("*.png")):
                mlflow.log_artifact(str(path))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    figures(args.folder)
    accuracy_figure(args.folder)
    if args.tracking:
        track(args.folder, args.tracking)
