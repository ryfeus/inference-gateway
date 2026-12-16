"""Visualize Phase 8.6 non-preemptive blocking, batching, cache pressure and recovery."""

import argparse
import csv
from pathlib import Path
from statistics import mean

import matplotlib.pyplot as plt
from dispatch_cases import BUDGETS, LENGTHS, PHASES, POLICIES, SHAPES, WINDOWS


def plot(root):
    def table(name):
        with (root / f"{name}.csv").open() as f:
            return list(csv.DictReader(f))

    def average(rows, metric, **fields):
        return mean(
            float(r[metric]) for r in rows if all(r[k] == str(v) for k, v in fields.items())
        )

    fig, axes = plt.subplots(2, 2, figsize=(11.4, 7.8), layout="constrained")
    colors = ["#304965", "#cb5a2e", "#238075", "#905b94", "#887227"]
    blocking = table("blocking")
    a, b, c, d = axes.flat
    a.set_title("Urgent request behind a cold encode", loc="left")
    x = range(len(LENGTHS))
    queue = [average(blocking, "urgent_wait_ms", size=size) for size in LENGTHS]
    service = [average(blocking, "urgent_service_ms", size=size) for size in LENGTHS]
    a.bar(x, queue, label="Queue", color=colors[0])
    a.bar(x, service, bottom=queue, label="Service", color=colors[1])
    a.set_xticks(x, [f"{n // 1024}K" for n in LENGTHS])
    a.set_ylabel("Mean time (ms)")
    a.set_xlabel("Cold state length in tokens")
    a.legend(frameon=False, loc="upper left")

    batches = table("batching")
    b.set_title("Eight staggered questions", loc="left")
    for i, mode in enumerate(SHAPES):
        b.plot(
            range(len(WINDOWS)),
            [1000 * average(batches, "seconds", mode=mode, window=k) for k in WINDOWS],
            label=mode.capitalize(),
            marker="o",
            color=colors[i],
        )
    b.set_xticks(range(len(WINDOWS)), [*list(WINDOWS)[:-1], "Adaptive"])
    b.set_xlabel("Collection window (ms)")
    b.set_ylabel("Mean burst duration (ms)")
    b.legend(frameon=False, ncols=3, fontsize=9, loc="lower center")
    b.set_ylim(bottom=0)

    pressure = table("pressure")
    c.set_title("Second pass over 12 evolving states", loc="left")
    c.bar(
        [str(k) for k in BUDGETS],
        [average(pressure, "hits", budget_mib=k, sweep=1) for k in BUDGETS],
        color=colors[2],
    )
    c.set_xlabel("Per-tier KV budget (MiB)")
    c.set_ylabel("Mean hits across CPU and GPU")
    c.set_ylim(0, 12.8)
    c.set_yticks([0, 3, 6, 9, 12])

    phases = table("phases")
    d.set_title("Correct and on time across both workloads", loc="left")
    for i, policy in enumerate(POLICIES):
        d.plot(
            range(4),
            [
                100 * average(phases, "attainment", phase=phase, kind="all", policy=policy)
                for phase in PHASES
            ],
            label=policy.capitalize(),
            color=colors[i],
            marker=["o", "s", "^", "x", "D"][i],
            linewidth=1.8,
        )
    d.set_xticks(range(4), [p.capitalize() for p in PHASES])
    d.set_ylabel("Share of offered decisions (%)")
    d.set_ylim(0, 105)
    d.legend(frameon=False, fontsize=8, ncols=3, loc="lower center")
    for ax in axes.flat:
        ax.spines[["right", "top"]].set_visible(False)
        ax.grid(axis="y", alpha=0.17)
        ax.set_axisbelow(True)
    fig.suptitle("Decision scheduling on one NVIDIA L4", fontsize=16)
    fig.savefig(root / "dispatch.png", dpi=160)
    plt.close(fig)


def track(results, root):
    import mlflow

    root = root.resolve()
    root.mkdir(exist_ok=True, parents=True)
    mlflow.set_tracking_uri("sqlite:///" + str(root / "mlflow.db"))
    name = "phase86-scheduling"
    if mlflow.get_experiment_by_name(name) is None:
        mlflow.create_experiment(name, artifact_location=(root / "artifacts").as_uri())
    mlflow.set_experiment(name)
    with (results / "runs.csv").open() as f:
        for r in csv.DictReader(f):
            params = {k: r[k] for k in ("workload", "policy", "repeat")}
            with mlflow.start_run(run_name="-".join(params.values())):
                mlflow.log_params(params)
                mlflow.log_metrics({k: float(r[k]) for k in r if k not in params and r[k]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    plot(args.results)
    if args.tracking:
        track(args.results, args.tracking)
