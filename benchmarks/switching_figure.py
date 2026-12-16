"""Plot recurring false entries and matched recovery across disruption times."""

import csv
import sys
from collections import Counter
from pathlib import Path

import matplotlib.pyplot as plt

INK = "#162e40"
MUTED = "#496476"
GREEN = "#03786b"
ORANGE = "#bf482b"


def render(root):
    with (root / "days.csv").open() as f:
        days = [r for r in csv.DictReader(f) if r["scenario"] == "recurring"]
    with (root / "summary.csv").open() as f:
        summary = {(r["scenario"], r["policy"]): r for r in csv.DictReader(f)}

    fig, (frequency, timing) = plt.subplots(1, 2, figsize=(12.5, 5.15))
    fig.subplots_adjust(left=0.055, right=0.975, wspace=0.16, bottom=0.17, top=0.68)
    fig.text(
        0.027,
        0.889,
        "A higher threshold filtered noise and still caught evening shifts",
        fontsize=18.8,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.028,
        0.81,
        "Phase 18C    /    40 synthetic days per scenario    /    15-minute decisions",
        color=MUTED,
        fontsize=11.5,
    )
    for ax in (frequency, timing):
        ax.spines[:].set_visible(False)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, colors=INK, labelsize=10, pad=6)
        ax.grid(axis="y", color="#e1e8ec", lw=0.8)
    frequency.set_title(
        "Days by number of unnecessary fallback entries",
        loc="left",
        weight="bold",
        color=INK,
        fontsize=12,
        pad=31,
    )
    frequency.axvspan(-0.5, 2.5, color="#e4f4ef", zorder=-1, lw=0)
    frequency.axvline(2.5, lw=1, color=GREEN, linestyle="--")
    frequency.text(2.85, 17, "Daily limit of two", color=GREEN, weight="bold", fontsize=10)
    for offset, key, label, color in (
        (-0.2, "fast", "Original (0.50)", INK),
        (0.2, "selective", "Higher threshold (0.75)", GREEN),
    ):
        counts = Counter(int(r["entries"]) for r in days if r["policy"] == key)
        frequency.bar(
            [x + offset for x in range(10)],
            [counts[x] for x in range(10)],
            0.38,
            label=label,
            color=color,
        )
    frequency.set_xticks(range(10))
    frequency.set_xlim(-0.5, 9.5)
    frequency.set_ylim(0, 18.6)
    frequency.set_yticks([0, 4, 8, 12, 16])
    frequency.set_xlabel("Entries per day under recurring demand", labelpad=10, color=MUTED)
    timing.set_title(
        "Days with timely detection and recovery",
        loc="left",
        weight="bold",
        color=INK,
        fontsize=12,
        pad=31,
    )
    times = ("morning", "temporary", "midday", "evening")
    for offset, key, label, color in (
        (-0.255, "fast", "Original", INK),
        (0, "capped", "Hard cap", ORANGE),
        (0.255, "selective", "Higher threshold", GREEN),
    ):
        values = [int(summary[name, key]["recovered_days"]) for name in times]
        bars = timing.bar([x + offset for x in range(4)], values, 0.23, color=color, label=label)
        timing.bar_label(bars, color=color, padding=2, fontsize=10, weight="bold")
    timing.set_yticks([0, 10, 20, 30, 40])
    timing.set_ylim(0, 44)
    timing.set_xticks(range(4), ["02:00", "06:00", "12:00", "18:00"])
    timing.set_xlabel("Start of four-hour shift", labelpad=10, color=MUTED)
    for ax in (frequency, timing):
        ax.legend(
            loc="lower left",
            bbox_to_anchor=(-0.02, 1.01),
            ncol=3,
            frameon=False,
            handlelength=1,
            handletextpad=0.5,
            columnspacing=1.4,
            fontsize=10,
            labelcolor=INK,
        )
    fig.savefig(root / "switching.png", dpi=140, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
