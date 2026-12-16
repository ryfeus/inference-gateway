"""Plot the two Phase 8.5 primary outcomes and record treatment metrics in MLflow."""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
from decision_figures import table


def track_treatments(rows, results, root, name, dimensions):
    import mlflow

    root = root.resolve()
    root.mkdir(exist_ok=True, parents=True)
    mlflow.set_tracking_uri("sqlite:///" + str(root / "mlflow.db"))
    if mlflow.get_experiment_by_name(name) is None:
        mlflow.create_experiment(name, artifact_location=(root / "artifacts").as_uri())
    mlflow.set_experiment(name)
    for row in rows:
        with mlflow.start_run(run_name="-".join(row[k] for k in dimensions)):
            mlflow.log_params({k: row[k] for k in (*dimensions, "unique_cases", "offered")})
            mlflow.log_metrics(
                {
                    k: float(row[k])
                    for k in ("goodput", "attainment", "accuracy", "brier", "ece", "p95_ms")
                    if row[k]
                }
            )
            mlflow.log_artifact(str(results / "policies.csv"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    rows = sorted(table(args.results, "policies"), key=lambda r: float(r["goodput"]))
    labels = []
    colors = []
    for r in rows:
        if r["mode"] in ("off", "on"):
            labels.append(f"Qwen3 · prefix cache {r['mode']}")
            colors.append("#b75c2b")
        else:
            labels.append(f"Decider · {r['policy']} · {r['mode']}")
            colors.append("#207663" if r["mode"] == "registered" else "#386482")
    fig, (rate, share) = plt.subplots(1, 2, figsize=(10, 5.6), layout="constrained", sharey=True)
    for ax, key, title, unit, scale in [
        (rate, "goodput", "Correct and on time per second", "decisions / elapsed second", 1),
        (share, "attainment", "Correct and on time per offer", "percent of offered decisions", 100),
    ]:
        bars = ax.barh(labels, [float(r[key]) * scale for r in rows], color=colors, height=0.66)
        ax.bar_label(bars, fmt="%.1f", padding=4, fontsize=8)
        ax.margins(x=0.18)
        ax.set(title=title, xlabel=unit)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
    share.set_xlim(0, 116)
    share.set_xticks([0, 25, 50, 75, 100])
    fig.suptitle("Held-out two-decision sessions on one NVIDIA L4", fontsize=14)
    fig.savefig(args.results / "context-policies.png", dpi=160)
    plt.close(fig)
    if args.tracking:
        track_treatments(
            rows, args.results, args.tracking, "phase85-decision-context", ("policy", "mode")
        )


if __name__ == "__main__":
    main()
