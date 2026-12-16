"""Regenerate the capacity and delivery plots from validated Phase 20 tables."""

import csv
import sys
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

INK = "#172f41"
MUTED = "#465f6c"
BLUE = "#2b61a0"
ORANGE = "#c05018"
TEAL = "#047d76"
MIXES = {"balanced": "Balanced", "batch": "Batch heavy", "reversal": "Reversal"}
POLICIES = {
    "shared": "Shared FCFS",
    "priority": "Shared priority",
    "dedicated": "Dedicated",
    "adaptive": "Adaptive",
}


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def style():
    plt.rcParams.update(
        {
            "text.color": INK,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "font.size": 10,
            "axes.titlecolor": INK,
            "axes.labelcolor": MUTED,
            "axes.spines.top": False,
            "axes.spines.left": False,
            "axes.spines.right": False,
            "axes.spines.bottom": False,
            "xtick.major.size": 0,
            "ytick.major.size": 0,
        }
    )


def pair(rows):
    def value(key):
        return sum(float(r[key]) for r in rows)

    return (
        median(float(r["stall95_ms"]) for r in rows),
        100 * value("batch_wins") / value("batch_offers"),
        value("wins") / value("seconds"),
    )


def changes(root):
    rows = read(root / "groups.csv")
    fig, axes = plt.subplots(1, 3, figsize=(13, 8.3))
    fig.subplots_adjust(left=0.165, right=0.977, top=0.773, bottom=0.111, wspace=0.26)
    fig.text(
        0.034, 0.931, "What changes when the prefill budgets diverge?", fontsize=20, weight="bold"
    )
    fig.text(
        0.035,
        0.885,
        "Two L4s   /   Three repeats at each traffic mix   /   "
        "Budgets in tokens per scheduling iteration",
        fontsize=11,
        color=MUTED,
    )
    keys = [("Equal    2,048  /  2,048", BLUE, "o"), ("Split    512  /  4,096", ORANGE, "D")]
    fig.legend(
        handles=[
            Line2D([], [], color=c, marker=m, ls="", label=k, markersize=7) for k, c, m in keys
        ],
        loc="upper left",
        bbox_to_anchor=(0.027, 0.871),
        frameon=False,
        ncol=2,
        handlelength=1,
    )
    labels, ys, values = [], [], []
    for i, (mix, title) in enumerate(MIXES.items()):
        y0 = 5.35 * i
        axes[0].text(
            -0.54,
            y0 - 0.79,
            title,
            fontsize=11,
            weight="bold",
            transform=axes[0].get_yaxis_transform(),
            va="center",
        )
        for j, (policy, label) in enumerate(POLICIES.items()):
            ys.append(y0 + j)
            labels.append(label)
            subset = [r for r in rows if r["policy"] == policy and r["mix"] == mix]
            values.append(
                [pair([r for r in subset if r["budget"] == b]) for b in ("equal", "split")]
            )
    titles = ("Ongoing p95 gap  ·  ms", "Batch on time  ·  %", "All on time  ·  requests/s")
    for col, ax in enumerate(axes):
        ax.set_title(titles[col], loc="left", weight="bold", fontsize=11, pad=12)
        ax.set_ylim(14.38, -1.26)
        ax.set_yticks(ys, labels=labels if col == 0 else [])
        ax.tick_params(axis="y", pad=10)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#dce4e8", lw=0.7)
        for k in range(2):
            ax.axhline(4.01 + 5.35 * k, color="#c5d2dc", lw=0.8, xmin=0, xmax=1)
        top = max(v[col] for a in values for v in a)
        if col == 0:
            ax.set_xscale("log")
            ax.minorticks_off()
            ticks = [t for t in (30, 60, 120, 250, 500, 1000, 2000, 4000) if t <= top * 1.15]
            ax.set_xticks(ticks, [str(t) for t in ticks])
            ax.set_xlim(26, top * 1.2)
        elif col == 1:
            ax.set_xlim(50, 103)
        else:
            ax.set_xlim(0, top * 1.055)
        for y, (a, b) in zip(ys, values, strict=True):
            ax.plot([a[col], b[col]], [y - 0.103, y + 0.103], color="#879da9", lw=1.6)
            for value, dy, (_, c, m) in zip((a, b), (-0.103, 0.103), keys, strict=True):
                ax.plot(value[col], y + dy, marker=m, color=c, ms=6.3, mec="white", mew=0.65)
    fig.text(
        0.035,
        0.035,
        "Gaps use the median repeat p95 on a log scale. "
        "Delivery pools timely streams. Rates include time to drain both hosts.",
        fontsize=10,
        color=MUTED,
    )
    fig.savefig(root / "budgets.png", dpi=145)
    plt.close(fig)


def load_trace(root):
    rows = read(root / "requests.csv")
    selected = [
        r
        for r in rows
        if r["rep"] == "1"
        and r["mix"] == "reversal"
        and r["budget"] == "split"
        and r["policy"] in ("dedicated", "adaptive")
    ]
    fig, axes = plt.subplots(2, 1, figsize=(11.6, 6.8), sharex=True, sharey=True)
    fig.subplots_adjust(left=0.09, right=0.97, bottom=0.158, top=0.748, hspace=0.46)
    fig.text(0.038, 0.919, "Where does the second wave go?", fontsize=20, weight="bold")
    fig.text(
        0.039,
        0.866,
        "Reversal workload   /   Second repeat   /   "
        "Outstanding requests from submission to stream closure",
        fontsize=11,
        color=MUTED,
    )
    end = max(float(r["finish_ms"]) for r in selected) / 1000
    for ax, policy in zip(axes, ("dedicated", "adaptive"), strict=True):
        ax.set_title(POLICIES[policy], loc="left", weight="bold", fontsize=11, pad=8)
        ax.set_axisbelow(True)
        ax.grid(axis="y", lw=0.65, color="#dce4e8")
        ax.axvspan(24, 25.7, color="#ede6d8")
        ax.axvline(24, color="#9e7950", ls="--", lw=1.1)
        ax.set_ylabel("Open requests")
        ax.set_xlim(0, end + 0.6)
        for lane, color, label in (("0", BLUE, "512 tokens"), ("1", TEAL, "4,096 tokens")):
            events = []
            for r in selected:
                if r["policy"] == policy and r["lane"] == lane:
                    events.extend(
                        [(float(r["start_ms"]) / 1000, 1), (float(r["finish_ms"]) / 1000, -1)]
                    )
            x, y = [0], [0]
            for t, d in sorted(events):
                x.append(t)
                y.append(y[-1] + d)
            ax.step([*x, end], [*y, 0], where="post", color=color, label=label, lw=2)
        ax.legend(loc="upper right", ncol=2, frameon=False)
    axes[-1].set_xlabel("Time since first release (seconds)")
    fig.text(
        0.039,
        0.035,
        "Shading marks 18 routing and interactive arrivals at 24.0–25.7 seconds. "
        "Open requests include those waiting for an engine slot.",
        fontsize=9.6,
        color=MUTED,
    )
    fig.savefig(root / "reversal.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    style()
    changes(Path(sys.argv[1]))
    load_trace(Path(sys.argv[1]))
