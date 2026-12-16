"""Plot measured placement results and the separate serial intervention."""

import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt

INK = "#173446"
MUTED = "#415d6a"
ORANGE = "#bf5020"
TEAL = "#007a70"
BLUE = "#34639b"


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def heading(fig, title, subtitle):
    fig.text(0.035, 0.907, title, fontsize=18, weight="bold")
    fig.text(0.036, 0.843, subtitle, fontsize=11, color=MUTED)


def placement(root):
    data = read(root / "breakdown.csv")
    rows = {
        (r["arm"], r["policy"]): r for r in data if r["repeat"] == "pooled" and r["by"] == "all"
    }
    fig, axes = plt.subplots(1, 2, figsize=(11.6, 5.45))
    fig.subplots_adjust(left=0.125, right=0.974, bottom=0.165, top=0.68, wspace=0.18)
    heading(
        fig,
        "Fewer timely answers with copying than with prediction alone",
        "Moving hotspot   /   three repeats per cache size   /   108 offers per policy",
    )
    policies = [
        ("home", "Fixed owner", MUTED),
        ("cache_first", "Cache first", TEAL),
        ("predicted", "Predicted", BLUE),
        ("copy", "Predicted + copy", ORANGE),
    ]
    for column, (field, title, limit) in enumerate(
        [("wins", "Correct and on time", 108), ("rate", "Correct and on time per second", 1)]
    ):
        ax = axes[column]
        ax.set_title(title, loc="left", fontsize=12, weight="bold", pad=11)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#e6ecef")
        ax.set_xlim(0, limit)
        ax.set_ylim(2.51, -0.51)
        ax.set_yticks(
            range(3), ["Below\n24K", "At capacity\n16K", "Above\n12K"] if not column else [""] * 3
        )
        ax.tick_params(length=0, pad=7)
        for i, (policy, label, color) in enumerate(policies):
            for n, arm in enumerate(("below", "at", "above")):
                value = float(rows[arm, policy][field])
                y = n + 0.178 * (i - 1.5)
                ax.barh(y, value, height=0.143, color=color, label=label if n == 0 else None)
                ax.text(
                    value + 0.012 * limit,
                    y,
                    f"{value:.3f}" if column else f"{value:.0f}",
                    va="center",
                    fontsize=9,
                    color=color,
                    weight="bold",
                )
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="center left",
        bbox_to_anchor=(0.115, 0.775),
        frameon=False,
        ncols=4,
        fontsize=10,
    )
    fig.text(
        0.036,
        0.035,
        "Pressure compares 16K reusable tokens per owner with the cache budget shown at left. "
        "Rates include the final drain.",
        color=MUTED,
        fontsize=10,
    )
    fig.savefig(root / "placement.png", dpi=155)
    plt.close(fig)


def cascade(root):
    data = read(root / "controls" / "sweeps.csv")
    fig, ax = plt.subplots(figsize=(11.6, 4.9))
    fig.subplots_adjust(left=0.078, right=0.73, bottom=0.175, top=0.725)
    heading(
        fig,
        "After one cold placement in a full cache",
        "Serial control   /   cyclic order   /   timely answers per 96 requests (150 ms)",
    )
    phases = ["base", "load1", "load2", "load3", "load4", "recovery1", "recovery2", "recovery3"]
    ax.axvspan(4.5, 7.3, color="#ecf4f5")
    ax.axvline(0.5, color=MUTED, linestyle=":", lw=1)
    ax.text(0.43, 14, "Trigger", rotation=90, ha="right", color=MUTED, fontsize=10)
    ax.set_xlim(-0.2, 7.3)
    ax.set_ylim(-4, 104)
    ax.set_yticks([0, 24, 48, 72, 96])
    ax.set_xticks(
        range(8), ["Base", "Load 1", "Load 2", "Load 3", "Load 4", "Slow 1", "Slow 2", "Slow 3"]
    )
    ax.tick_params(length=0, pad=6)
    ax.grid(axis="y", color="#dbe5ea")
    for policy, shock, label, color, marker, style in [
        ("remaining", "delay", "Matched delay", BLUE, "s", (0, (4, 3))),
        ("guard", "cold", "Cold + guard", TEAL, "o", "-"),
        ("home", "cold", "Cold + fixed owner", MUTED, "^", ":"),
        ("remaining", "cold", "Cold + remaining work", ORANGE, "D", "-"),
    ]:
        values = []
        for phase in phases:
            hits = [
                int(r["wins"])
                for r in data
                if (r["arm"], r["order"], r["policy"], r["shock"], r["phase"])
                == ("tight", "cycle", policy, shock, phase)
            ]
            if len(hits) != 3:
                raise ValueError("Missing paired sweep")
            values.append(sum(hits))
        ax.plot(
            range(8),
            values,
            marker=marker,
            label=f"{label}  ·  {sum(values)}",
            color=color,
            lw=2.4,
            linestyle=style,
            ms=6,
            mfc="white" if shock == "delay" else color,
        )
    ax.legend(
        loc="center left",
        bbox_to_anchor=(1.02, 0.54),
        frameon=False,
        title="Timely answers out of 768",
        title_fontsize=11,
        fontsize=10,
        labelspacing=1.4,
        alignment="left",
    )
    fig.text(
        0.036,
        0.035,
        "Each sweep combines three repeats. "
        "Recovery slows the release interval from 80 to 240 ms per pair of requests.",
        color=MUTED,
        fontsize=10,
    )
    fig.savefig(root / "intervention.png", dpi=155)
    plt.close(fig)


if __name__ == "__main__":
    plt.rcParams.update(
        {
            "font.size": 10,
            "text.color": INK,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.left": False,
            "axes.spines.bottom": False,
            "axes.titlecolor": INK,
        }
    )
    placement(Path(sys.argv[1]))
    cascade(Path(sys.argv[1]))
