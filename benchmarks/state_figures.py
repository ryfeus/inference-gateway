"""Plot the repeated Phase 8 measurements and track each storage tier in MLflow."""

import argparse
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt
from decision_figures import table

SIZES = (1024, 4096, 8192, 16384)


def values(rows, field, **filters):
    return [float(r[field]) for r in rows if all(r[k] == str(v) for k, v in filters.items())]


def figure(folder):
    primary = table(folder, "primary")
    regs = table(folder, "registrations")
    colors = {
        "full_independent": "#52525b",
        "native_joint": "#316b88",
        "gpu_batch": "#117153",
        "cpu_batch": "#b34f25",
    }
    names = {
        "full_independent": "Independent full passes",
        "native_joint": "Native joint request",
        "gpu_batch": "Registered on GPU",
        "cpu_batch": "Registered on CPU",
    }
    fig, (ax, stages) = plt.subplots(1, 2, figsize=(10.3, 4.4), layout="constrained")
    for i, (mode, label) in enumerate(names.items()):
        ys = [
            median(values(primary, "seconds", state_tokens=s, questions=16, mode=mode))
            for s in SIZES
        ]
        ax.plot(
            range(4),
            ys,
            marker=("o", "s", "o", "D")[i],
            linestyle=("-", "-", "-", "--")[i],
            color=colors[mode],
            label=label,
        )
    ax.set(
        yscale="log",
        ylabel="Wall time for all 16 decisions (s, log scale)",
        title="Sixteen questions on the same state",
    )
    ax.legend(frameon=False, fontsize=8)
    for label, key, rows, filters, color, style in [
        ("Initial GPU encode", "encode_ms", regs, {"tier": "gpu"}, "#316b88", "-"),
        ("GPU to CPU at registration", "offload_ms", regs, {"tier": "cpu"}, "#b34f25", "--"),
        (
            "CPU to GPU per joint query",
            "restore_ms",
            primary,
            {"mode": "cpu_joint"},
            "#117153",
            "-",
        ),
    ]:
        ys = [median(values(rows, key, state_tokens=s, questions=16, **filters)) for s in SIZES]
        stages.plot(range(4), ys, marker="o", color=color, linestyle=style, label=label)
    stages.set(
        yscale="log",
        ylabel="Synchronized elapsed time (ms, log scale)",
        title="Encoding and copying frozen state",
    )
    stages.legend(frameon=False, fontsize=8)
    for axis in (ax, stages):
        axis.set(xticks=range(4), xticklabels=["1K", "4K", "8K", "16K"], xlabel="Raw state tokens")
        axis.grid(axis="y", alpha=0.22)
        axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(folder / "state-reuse.png", dpi=160)
    plt.close(fig)


def track(folder, tracking):
    import mlflow

    tracking.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri("sqlite:///" + str((tracking / "mlflow.db").resolve()))
    experiment = "phase8-decider-state-reuse"
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(
            experiment, artifact_location=(tracking / "artifacts").resolve().as_uri()
        )
    mlflow.set_experiment(experiment)
    primary, eq = (table(folder, k) for k in ("primary", "equivalence"))
    settings = dict(
        line.split("=", 1) for line in Path("serving/models.env").read_text().splitlines() if line
    )
    for tier in ("gpu", "cpu"):
        mode = tier + "_batch"
        a = [r for r in eq if r["reference"] == "full_independent" and r["mode"] == mode]
        anchor = dict(mode=mode, state_tokens=16384, questions=16)
        with mlflow.start_run(run_name=tier):
            mlflow.log_params(
                dict(
                    tier=tier,
                    model=settings["DEC_MODEL"],
                    revision=settings["DEC_REV"],
                    gpu="NVIDIA L4",
                    strands_decider="0.4.0",
                    dtype="bfloat16",
                    repeats=3,
                    states=SIZES,
                    questions=[1, 4, 8, 16],
                    candidates=8,
                    window_ms=4,
                    max_requests=16,
                    cache_mib=1536,
                    slots=16,
                    ttl_s=900,
                )
            )
            mlflow.log_metrics(
                dict(
                    decisions=sum(int(r["decisions"]) for r in a),
                    same_top_as_full=sum(int(r["same_top"]) for r in a),
                    max_probability_delta=max(float(r["max_abs"]) for r in a),
                    anchor_median_s=median(values(primary, "seconds", **anchor)),
                    anchor_median_transfer_bytes=median(
                        values(primary, "transfer_bytes", **anchor)
                    ),
                )
            )
            for p in sorted(folder.iterdir()):
                if p.suffix in {".csv", ".json", ".png"}:
                    mlflow.log_artifact(str(p))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("results", type=Path)
    cli.add_argument("--tracking", type=Path)
    args = cli.parse_args()
    figure(args.results)
    if args.tracking:
        track(args.results, args.tracking)
