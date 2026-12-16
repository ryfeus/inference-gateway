"""Plot matched Phase 9A outcomes and optionally track every measured treatment."""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
from context_figures import track_treatments
from decision_figures import table

SERIES = (
    ("decider", "fresh", "Decider · fresh", "#176356"),
    ("qwen3", "off", "Qwen3 · cache off", "#b5cee0"),
    ("qwen3", "on", "Qwen3 · cache on", "#356588"),
    ("qwen35", "off", "Qwen3.5 · cache off", "#eec5a8"),
    ("qwen35", "on", "Qwen3.5 · cache on", "#a05328"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    rows = table(args.results, "policies")
    index = {(r["model"], r["policy"], r["mode"]): r for r in rows}
    fig, axes = plt.subplots(1, 2, sharey=True, figsize=(10, 6.8), layout="constrained")
    policies = ("full", "structured", "summary")
    for ax, key, scale, title in zip(
        axes,
        ("goodput", "attainment"),
        (1, 100),
        ("Correct and on time per second", "Correct and on time per offer (%)"),
        strict=True,
    ):
        for offset, (model, mode, label, color) in enumerate(SERIES):
            ys = [group * 6 + offset for group in range(len(policies))]
            values = [float(index[model, policy, mode][key]) * scale for policy in policies]
            bars = ax.barh(ys, values, color=color, height=0.75, label=label)
            ax.bar_label(bars, fmt="%.1f", fontsize=8, padding=3)
        ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
        ax.set_axisbelow(True)
        ax.grid(axis="x", alpha=0.15)
        ax.spines[["left", "right", "top"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
        ax.margins(x=0.15)
    axes[0].set_yticks([2, 8, 14], ["Full history", "Structured", "Latest update"])
    axes[0].invert_yaxis()
    axes[1].set_xlim(0, 115)
    axes[1].set_xticks([0, 25, 50, 75, 100])
    fig.suptitle("Agent decisions on one NVIDIA L4", fontsize=16)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside lower center", ncols=3)
    fig.savefig(args.results / "matched-decisions.png", dpi=160)
    plt.close(fig)
    if args.tracking:
        track_treatments(
            rows,
            args.results,
            args.tracking,
            "phase9a-generative-decisions",
            ("model", "policy", "mode"),
        )


if __name__ == "__main__":
    main()
