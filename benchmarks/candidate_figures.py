"""Plot Phase 9B quality-adjusted goodput and the cost of candidate catalog edits."""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
from candidate_report import HISTORICAL
from context_figures import track_treatments
from decision_figures import table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    policies = table(args.results, "policies")
    history = table(HISTORICAL, "policies")
    treatments = [
        (
            "Decider · fresh",
            [r for r in history if r["model"] == "decider" and r["mode"] == "fresh"],
            "#266953",
        ),
        (
            "Qwen3 · prefix",
            [r for r in history if r["model"] == "qwen3" and r["mode"] == "on"],
            "#4b7494",
        ),
        (
            "Qwen3.5 · prefix",
            [r for r in history if r["model"] == "qwen35" and r["mode"] == "on"],
            "#836291",
        ),
        ("CLM · fresh", [r for r in policies if r["mode"] == "fresh"], "#dfaa78"),
        ("CLM · action cache", [r for r in policies if r["mode"] == "cached"], "#9e542c"),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(10, 6), layout="constrained", sharey=True)
    for ax, key, scale, title in zip(
        axes,
        ("goodput", "attainment"),
        (1, 100),
        ("Correct and on time per second", "Correct and on time per offer (%)"),
        strict=True,
    ):
        for i, (label, rows, color) in enumerate(treatments):
            values = {r["policy"]: float(r[key]) * scale for r in rows}
            bars = ax.barh(
                [i, i + 6, i + 12],
                [values[p] for p in ("full", "structured", "summary")],
                height=0.75,
                color=color,
                label=label,
            )
            ax.bar_label(bars, fmt="%.1f", padding=3, fontsize=8)
        ax.set_title(title, loc="left")
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="x", alpha=0.15)
        ax.margins(x=0.15)
    axes[0].set_yticks([2, 8, 14], ["Full history", "Structured", "Latest update"])
    axes[0].invert_yaxis()
    axes[1].set_xlim(0, 116)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside lower center", ncols=3)
    fig.suptitle("Matched agent decisions on one NVIDIA L4")
    fig.savefig(args.results / "candidate-reuse.png", dpi=160)
    plt.close(fig)
    if args.tracking:
        track_treatments(
            policies, args.results, args.tracking, "phase9b-candidate-reuse", ("policy", "mode")
        )


if __name__ == "__main__":
    main()
