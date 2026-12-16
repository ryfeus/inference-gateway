"""Plot residency and delivery independently from verified Phase 17A tables."""

import csv
import sys
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter


def plot(root):
    def read(name):
        with (root / name).open() as f:
            return list(csv.DictReader(f))

    hot = read("hot.csv")
    delivery = read("delivery.csv")
    colors = ["#697383", "#164860", "#b45c13", "#007865"]
    names = ["Cache off", "Native", "Refresh", "GPU hold"]
    arms = ["off", "native", "refresh", "hold"]
    plt.rcParams.update(
        {
            "font.size": 11,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.left": False,
            "axes.spines.bottom": False,
            "axes.titleweight": "bold",
            "axes.titlepad": 18,
            "axes.labelcolor": "#384c59",
            "text.color": "#172f40",
            "xtick.color": "#384c59",
            "ytick.color": "#384c59",
        }
    )
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.4), gridspec_kw={"width_ratios": [1, 1.2, 1.2]})
    fig.subplots_adjust(left=0.105, right=0.982, bottom=0.25, top=0.685, wspace=0.32)
    fig.text(0.017, 0.90, "After a burst of one-off prompts", fontsize=19, weight="bold")
    fig.text(
        0.018,
        0.83,
        "One L4   /   vLLM 0.35.0   /   three paired repeats   /   2K, 4K and 8K shared prefixes",
        fontsize=11,
        color="#425968",
    )
    for column, (ax, title) in enumerate(
        zip(axes, ["Full GPU hits", "First token on return", "Correct and on time"], strict=True)
    ):
        ax.set_title(title, loc="left")
        ax.set_yticks(range(4), names if column == 0 else [""] * 4)
        ax.tick_params(length=0, pad=8)
        ax.set_ylim(3.6, -0.6)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#e2e9ee")
        for i, arm in enumerate(arms):
            sample = [r for r in hot if r["arm"] == arm and r["query"] == "high"]
            if column == 0:
                x = sum(r["full_local"] == "True" for r in sample)
                ax.barh(i, x, color=colors[i], height=0.48)
                ax.text(x + 0.28, i, f"{x}/9", va="center", weight="bold")
            elif column == 1:
                values = [float(r["ttft_s"]) for r in sample if r["ttft_s"]]
                x = median(values)
                ax.plot([min(values), max(values)], [i, i], lw=3, c=colors[i], alpha=0.45)
                ax.scatter(x, i, s=68, c=colors[i], zorder=3)
                ax.text(
                    x,
                    i - 0.28,
                    f"{x:.2f} s",
                    ha="center",
                    weight="bold",
                    fontsize=10,
                    bbox={"facecolor": "white", "edgecolor": "none", "pad": 1},
                )
            else:
                row = next(
                    r
                    for r in delivery
                    if r["workload"] == "synthetic"
                    and r["role"] == "all"
                    and r["arm"] == arm
                    and r["repeat"] == "pooled"
                )
                x = float(row["fraction"])
                ax.barh(i, x, color=colors[i], height=0.48)
                ax.text(x + 0.02, i, f"{row['useful']}/{row['offers']}", va="center", weight="bold")
    axes[0].set_xticks([0, 3, 6, 9])
    axes[0].set_xlim(0, 11.8)
    axes[1].axvline(5, ls="--", c="#ad3d42", lw=1.4, zorder=0)
    axes[1].set_xlim(
        0,
        max(
            9, max(float(r["ttft_s"]) for r in hot if r["arm"] in arms and r["query"] == "high") + 1
        ),
    )
    axes[2].set_xlim(0, 1.1)
    axes[2].set_xticks([0, 0.5, 1])
    axes[2].xaxis.set_major_formatter(PercentFormatter(1))
    fig.text(
        0.018,
        0.075,
        "First two panels show the first hot request after 48K unique tokens. "
        "Dots show medians, lines show ranges and the dashed line marks 5 s.\n"
        "The final panel includes all labeled traffic from construction through drain. "
        "Refresh work consumes time without earning credit.",
        fontsize=10,
        color="#425968",
        linespacing=1.5,
    )
    fig.savefig(root / "residency.png", dpi=165)
    plt.close(fig)


if __name__ == "__main__":
    plot(Path(sys.argv[1]))
