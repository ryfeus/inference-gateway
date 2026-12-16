"""Show pooled and repeat-level differences without treating a wave as one request."""

import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

INK = "#183449"
SLATE = "#456377"
TEAL = "#00746b"


def render(root):
    with (root / "added.csv").open() as f:
        rows = {(r["rep"], int(r["span_ms"])): r for r in csv.DictReader(f)}
    spans = sorted({s for _, s in rows})
    fig, axes = plt.subplots(1, 3, figsize=(12.8, 5.3))
    fig.subplots_adjust(left=0.113, right=0.976, bottom=0.26, top=0.665, wspace=0.22)
    fig.text(
        0.033,
        0.89,
        "How much time does forwarding add before token one?",
        fontsize=19,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.034,
        0.815,
        "Fixed replies on local CPU    /    24 arrivals per wave    /    "
        "144 waves and 3,456 matched pairs per span",
        fontsize=11,
        color=SLATE,
    )
    for i, (ax, q) in enumerate(zip(axes, (50, 95, 99), strict=True)):
        ax.spines[:].set_visible(False)
        ax.set_title(
            "Median" if q == 50 else f"p{q}",
            loc="left",
            color=INK,
            fontsize=12,
            weight="bold",
            pad=10,
        )
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#dce4e8", linewidth=0.75)
        ax.tick_params(length=0, labelsize=9.5, colors=SLATE, pad=6)
        key = f"ttft_p{q}"
        vals = [float(r[key]) for r in rows.values()]
        low, high = min(*vals, 0), max(*vals, 1)
        scale = high - low
        ax.set_xlim(low - 0.04 * scale, high + 0.38 * scale)
        ax.axvline(0, color="#7d939e", lw=1)
        ax.set_ylim(len(spans) - 0.5, -0.5)
        ax.set_yticks(
            range(len(spans)),
            [("Together" if not s else f"{s} ms span") if not i else "" for s in spans],
        )
        for y, s in enumerate(spans):
            pooled = float(rows["pooled", s][key])
            runs = [float(rows[str(j), s][key]) for j in range(3)]
            ax.barh(y, pooled, height=0.40, color=TEAL)
            ax.scatter(
                runs,
                [y - 0.12, y, y + 0.12],
                s=33,
                color="white",
                edgecolors=INK,
                lw=1.15,
                zorder=3,
            )
            ax.text(
                high + scale * 0.36,
                y,
                f"{pooled:+.1f}",
                ha="right",
                va="center",
                color=INK,
                bbox=dict(facecolor="white", edgecolor="none", pad=1),
                weight="bold",
                fontsize=10,
            )
        ax.set_xlabel("Added time (ms)", color=SLATE, labelpad=8)
    fig.legend(
        handles=[
            Patch(color=TEAL, label="Pooled results (bars and labels)"),
            Line2D(
                [],
                [],
                linestyle="none",
                marker="o",
                markerfacecolor="white",
                markeredgecolor=INK,
                label="Individual repeats",
            ),
        ],
        ncol=2,
        loc="lower left",
        bbox_to_anchor=(0.026, 0.036),
        frameon=False,
        labelcolor=INK,
    )
    fig.text(
        0.51,
        0.076,
        "Each panel uses its own scale. Times start at scheduled release.",
        fontsize=9.5,
        color=SLATE,
    )
    fig.savefig(root / "arrival-timing.png", dpi=140)
    plt.close(fig)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
