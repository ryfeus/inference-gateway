"""Render paired policy differences and the shifted-day allocation from public CSVs."""

import csv
import sys
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt

INK = "#172f43"
MUTED = "#496476"
GREEN = "#047467"
ORANGE = "#bd4428"
SCENARIOS = {
    "recurring": "Recurring demand",
    "shift_6h": "Peak six hours early",
    "unpredictable": "Random hourly pattern",
    "six_workers": "Six workers",
    "instant": "Instant switch",
    "switch_45m": "45-minute switch",
    "fast_service": "Service time −20%",
    "slow_service": "Service time +20%",
    "slow_link": "5 Gbit/s link",
    "jitter": "Arrival jitter",
}


def render(directory):
    def load(name):
        with (directory / f"{name}.csv").open() as f:
            return list(csv.DictReader(f))

    scores = {(r["scenario"], r["seed"], r["policy"]): float(r["score_pct"]) for r in load("runs")}
    seeds = sorted({seed for _, seed, _ in scores})
    cells = {r["cell"]: r for r in load("bursts")}
    slots = [r for r in load("timeline") if r["scenario"] == "shift_6h"]
    fig, (ax, alloc) = plt.subplots(1, 2, figsize=(12, 5.7))
    fig.subplots_adjust(left=0.172, right=0.975, top=0.73, bottom=0.17, wspace=0.31)
    fig.text(0.025, 0.910, "Forecasts helped until demand moved", weight="bold", size=21, color=INK)
    fig.text(
        0.027,
        0.85,
        "Simulated L4 fleet   /   15-minute decisions   /   30-minute model switch "
        "unless noted   /   three paired days",
        color=MUTED,
        size=11,
    )
    for axis in (ax, alloc):
        axis.spines[:].set_visible(False)
        axis.tick_params(length=0, colors=INK, labelsize=9.5, pad=5)
        axis.grid(axis="x", color="#e1e8ec", lw=0.8)
        axis.set_axisbelow(True)
    ax.set_title(
        "Forecast minus reactive score", loc="left", color=INK, size=12, weight="bold", pad=13
    )
    ax.axvline(0, color=MUTED, lw=1.1)
    for i, name in enumerate(SCENARIOS):
        diff = [
            scores[name, seed, "forecast_joint"] - scores[name, seed, "reactive"] for seed in seeds
        ]
        middle = median(diff)
        color = GREEN if middle >= 0 else ORANGE
        ax.plot([min(diff), max(diff)], [i, i], color=color, lw=2.3, solid_capstyle="round")
        ax.scatter([middle], [i], s=55, color=color, edgecolors="white", zorder=4)
        ax.text(
            5.35, i, f"{middle:+.2f}", ha="right", va="center", color=color, weight="bold", size=10
        )
    ax.set_yticks(range(len(SCENARIOS)), SCENARIOS.values())
    ax.set_xticks([-12, -8, -4, 0])
    ax.set_xlim(-12.7, 5.5)
    ax.set_ylim(len(SCENARIOS) - 0.5, -0.5)
    ax.set_xlabel("Percentage points  •  median and range", size=10, color=MUTED, labelpad=10)
    alloc.set_title(
        "Interactive workers when demand shifts",
        loc="left",
        color=INK,
        size=12,
        weight="bold",
        pad=13,
    )
    alloc.set_xlim(0, 24)
    alloc.set_ylim(0.5, 4.32)
    alloc.set_yticks([1, 2, 3, 4])
    alloc.set_xticks(range(0, 25, 4))
    alloc.set_xlabel(
        "Simulated hour  •  median workers per interval", color=MUTED, labelpad=10, size=10
    )
    alloc.axvspan(0, 6, color="#fce5ce", alpha=0.85, lw=0)
    alloc.axvspan(6, 12, color="#ebeff7", lw=0)
    alloc.text(3, 3.75, "Actual\npeak", ha="center", va="center", weight="bold", color=ORANGE)
    alloc.text(9, 3.75, "Predicted\npeak", ha="center", va="center", weight="bold", color=INK)
    for policy, label, color, style in (
        ("reactive", "Reactive", GREEN, "-"),
        ("forecast_joint", "Forecast", INK, "--"),
    ):
        values = [
            median(
                int(cells[r["interactive"]]["workers"])
                for r in slots
                if int(r["slot"]) == t and r["policy"] == policy
            )
            for t in range(96)
        ]
        alloc.stairs(
            values,
            [t / 4 for t in range(97)],
            baseline=None,
            color=color,
            linestyle=style,
            lw=2.5,
            label=label,
        )
    alloc.legend(loc="upper right", frameon=False, labelcolor=INK, fontsize=10)
    fig.savefig(directory / "planning.png", dpi=155)
    plt.close(fig)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
