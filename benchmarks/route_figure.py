"""Render the live cascade from the portable Phase 15 sweeps."""

import csv
import sys
from pathlib import Path

from matplotlib import pyplot as plt
from matplotlib.ticker import PercentFormatter

PANELS = (
    ("remaining", "Remaining work", "#bb4420"),
    ("home", "Fixed owner", "#2f6095"),
    ("guard", "Remaining work + guard", "#08776c"),
)
PHASES = ("base", "load1", "load2", "load3", "load4", "recovery1", "recovery2", "recovery3")


def render(folder):
    with (folder / "sweeps.csv").open() as f:
        data = list(csv.DictReader(f))
    fig, axes = plt.subplots(2, 1, figsize=(10, 5.9), sharex=True)
    fig.subplots_adjust(left=0.085, right=0.975, bottom=0.13, top=0.75, hspace=0.37)
    ink = "#142f44"
    fig.text(
        0.027,
        0.923,
        "One misplaced request can outlast the burst",
        size=19,
        color=ink,
        weight="bold",
    )
    fig.text(
        0.029,
        0.865,
        "Cyclic access at capacity    /    96 offers per sweep across three repeats",
        size=11,
        color="#435466",
    )
    for ax, field, title in zip(
        axes,
        ("misses", "wins"),
        ("Cache misses per offer", "Correct by 150 ms per offer"),
        strict=True,
    ):
        ax.axvspan(0.5, 4.5, color="#f9efe7", lw=0)
        ax.axvline(0.5, color="#a7866e", ls=":", lw=1.4)
        ax.set_title(title, loc="left", color=ink, fontsize=11, fontweight="bold")
        for policy, label, color in PANELS:
            points = []
            for phase in PHASES:
                subset = [
                    r
                    for r in data
                    if (r["arm"], r["policy"], r["order"], r["shock"], r["phase"])
                    == ("tight", policy, "cycle", "cold", phase)
                ]
                if len(subset) != 3 or sum(int(r["offered"]) for r in subset) != 96:
                    raise ValueError("Unpaired sweep")
                points.append(sum(int(r[field]) for r in subset) / 96)
            ax.plot(
                points,
                "o-",
                label=label,
                color=color,
                lw=2.5,
                markersize=6,
                markeredgecolor="white",
            )
        ax.yaxis.set_major_formatter(PercentFormatter(1, 0))
        ax.set_yticks([0, 0.25, 0.5, 0.75, 1])
        ax.set_ylim(-0.06, 1.06)
        ax.set_xlim(-0.15, 7.15)
        ax.spines[:].set_visible(False)
        ax.grid(axis="y", color="#d4dee4", lw=0.7)
        ax.tick_params(length=0, labelsize=9, pad=6, colors=ink)
    axes[1].set_xticks(
        range(8),
        [
            "Before",
            "Load 1",
            "Load 2",
            "Load 3",
            "Load 4",
            "Recovery 1",
            "Recovery 2",
            "Recovery 3",
        ],
    )
    axes[0].legend(
        ncol=3,
        loc="lower right",
        bbox_to_anchor=(1.01, 1.15),
        frameon=False,
        labelcolor=ink,
        fontsize=10,
    )
    fig.text(
        0.03,
        0.028,
        "Shading marks pairs every 80 ms. Recovery slows to one pair every 240 ms. "
        "Rejections count against delivery.",
        fontsize=9.2,
        color="#435466",
    )
    fig.savefig(folder / "cascade.png", dpi=154)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
