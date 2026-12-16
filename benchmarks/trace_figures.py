"""Plot paired held-out burst outcomes and record Phase 9C cells in local MLflow."""

import argparse
import csv
from pathlib import Path

import matplotlib.pyplot as plt
from trace_cases import ARMS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    with (args.results / "policies.csv").open() as f:
        rows = list(csv.DictReader(f))
    treatments = [(e, m) for e, modes in ARMS.items() for m in modes]
    labels = [
        "Decider fresh",
        "Decider joint",
        "Decider registered",
        "Qwen3.5 prefix off",
        "Qwen3.5 prefix on",
        "Qwen3.5 latest only",
        "CLM fresh",
        "CLM cached",
    ]
    fig, grid = plt.subplots(
        2, 2, figsize=(10, 7.2), layout="constrained", sharey=True, sharex="col"
    )
    for axes, workload in zip(grid, ("handoff", "verification"), strict=True):
        for ax, metric, scale, title in zip(
            axes,
            ("goodput", "attainment"),
            (1, 100),
            ("Correct on time per second", "Correct on time per offer (%)"),
            strict=True,
        ):
            for temp, offset, color in [("cold", -0.19, "#216a76"), ("warm", 0.19, "#d98348")]:
                lookup = {
                    (r["engine"], r["mode"]): float(r[metric]) * scale
                    for r in rows
                    if (r["profile"], r["workload"], r["temperature"]) == ("burst", workload, temp)
                }
                ax.barh(
                    [i + offset for i in range(len(labels))],
                    [lookup[t] for t in treatments],
                    height=0.34,
                    color=color,
                    label=temp.capitalize(),
                )
            ax.set_title(f"{workload.capitalize()} · {title}", fontsize=11, loc="left")
            ax.set_yticks(range(len(labels)), labels)
            ax.spines[["top", "right"]].set_visible(False)
            ax.grid(axis="x", alpha=0.17)
            ax.set_axisbelow(True)
            if metric == "attainment":
                ax.set_xlim(0, 100)
    grid[0, 0].invert_yaxis()
    fig.suptitle("Four-agent arrivals on one NVIDIA L4")
    fig.legend(*grid[0, 0].get_legend_handles_labels(), loc="outside lower center", ncols=2)
    fig.savefig(args.results / "trace-replay.png", dpi=160)
    plt.close(fig)
    if args.tracking:
        import mlflow

        root = args.tracking.resolve()
        root.mkdir(parents=True, exist_ok=True)
        mlflow.set_tracking_uri("sqlite:///" + str(root / "mlflow.db"))
        name = "phase9c-agent-traces"
        if mlflow.get_experiment_by_name(name) is None:
            mlflow.create_experiment(name, artifact_location=(root / "artifacts").as_uri())
        mlflow.set_experiment(name)
        for row in rows:
            params = {k: row[k] for k in ("engine", "mode", "workload", "profile", "temperature")}
            with mlflow.start_run(run_name="-".join(params.values())):
                mlflow.log_params(params)
                mlflow.log_metrics(
                    {
                        k: float(row[k])
                        for k in (
                            "goodput",
                            "attainment",
                            "correct_on_time",
                            "offered",
                            "p95_ms",
                            "goodput_including_startup",
                        )
                        if row[k]
                    }
                )


if __name__ == "__main__":
    main()
