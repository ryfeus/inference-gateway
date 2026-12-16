"""Show the detection delay and subsequent recovery from the pooled interval counts."""

import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

INK = "#172f43"
MUTED = "#476578"
GREEN = "#03786b"
ORANGE = "#ba482b"


def render(root):
    with (root / "profiles.csv").open() as f:
        rows = {(r["scenario"], r["policy"], int(r["slot"])): r for r in csv.DictReader(f)}

    fig, (loss, recovery) = plt.subplots(1, 2, figsize=(12.4, 5.35))
    fig.subplots_adjust(left=0.077, right=0.966, top=0.67, bottom=0.17, wspace=0.22)
    fig.text(
        0.025,
        0.892,
        "The first half hour accounted for the full interactive loss",
        size=19.5,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.026,
        0.815,
        "Phase 18B   /   12 days per scenario   /   15-minute decisions   /   eight simulated L4s",
        size=11.5,
        color=MUTED,
    )
    for ax in (loss, recovery):
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, colors=INK, labelsize=10, pad=6)
        ax.grid(axis="y", color="#e1e8ec", lw=0.8)
        ax.set_axisbelow(True)
    loss.set_title(
        "Interactive requests on time after an early peak",
        loc="left",
        color=INK,
        size=12,
        weight="bold",
        pad=31,
    )
    for offset, policy, label, color in (
        (-0.25, "reactive", "Always reactive", INK),
        (0, "fast", "15-min window", GREEN),
        (0.25, "hybrid", "30-min window", ORANGE),
    ):
        items = [rows["shift_6h", policy, t] for t in range(4)]
        rates = [100 * int(r["wins"]) / int(r["offered"]) for r in items]
        bars = loss.bar([i + offset for i in range(4)], rates, 0.224, color=color, label=label)
        loss.bar_label(bars, fmt="%.0f", padding=2.7, color=color, size=9.5)
    loss.legend(
        loc="lower left",
        bbox_to_anchor=(-0.02, 1.005),
        ncol=3,
        frameon=False,
        handlelength=1,
        handletextpad=0.5,
        columnspacing=1.2,
        fontsize=9.5,
        labelcolor=INK,
    )
    loss.set_xticks(range(4), ["0–15", "15–30", "30–45", "45–60"])
    loss.set_yticks(range(0, 101, 25))
    loss.yaxis.set_major_formatter(PercentFormatter(100))
    loss.set_ylim(0, 107)
    loss.set_xlabel("Minutes since the peak arrived six hours early", labelpad=12, color=MUTED)
    recovery.set_title(
        "Days in reactive mode during a temporary shift",
        loc="left",
        color=INK,
        size=12,
        weight="bold",
        pad=31,
    )
    recovery.text(
        0,
        1.055,
        "30-minute window   /   shift from 06:00 to 10:00",
        transform=recovery.transAxes,
        size=10,
        color=MUTED,
    )
    slots = range(20, 49)
    counts = [int(rows["temporary", "hybrid", t]["reactive_days"]) for t in slots]
    recovery.axvspan(6, 10, color="#f9eadf", lw=0, zorder=-1)
    recovery.step([t / 4 for t in slots], counts, where="post", lw=2.8, color=ORANGE)
    recovery.set_xticks(range(5, 13), [f"{t:02d}" for t in range(5, 13)])
    recovery.set_xlim(5, 12)
    recovery.set_ylim(-0.35, 12.9)
    recovery.set_yticks([0, 3, 6, 9, 12])
    recovery.text(8.0, 7.8, "All 12 switched by 06:30", ha="center", color=INK, weight="bold")
    recovery.annotate(
        "All 12 returned to\nforecasting at 10:45",
        (10.75, 0.1),
        xytext=(9.1, 3.5),
        ha="center",
        color=INK,
        weight="bold",
        arrowprops=dict(arrowstyle="->", color=INK, shrinkB=4),
    )
    recovery.set_xlabel("Simulated hour", color=MUTED, labelpad=12)
    fig.savefig(root / "hybrid.png", dpi=150, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
