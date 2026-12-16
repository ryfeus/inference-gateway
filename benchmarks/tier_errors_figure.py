"""Render the simulated response and protected-tier comparisons from public tables."""

import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

INK = "#152f46"
MUTED = "#486277"
TEAL = "#006f66"
RUST = "#b64620"
GRAY = "#92abba"
CASES = {
    "interactive_one": "Interactive +1",
    "urgent_one": "Urgent +1",
    "interactive_down": "Interactive −1",
    "interactive_two": "Interactive +2",
    "both_one": "Interactive +1, urgent +1",
    "mix": "Interactive +1, batch −1",
}


def render(root):
    with (root / "summary.csv").open() as src:
        data = {(r["scenario"], r["policy"]): r for r in csv.DictReader(src)}
    fig, (left, right) = plt.subplots(
        1, 2, figsize=(13.4, 6.7), gridspec_kw={"width_ratios": [1.1, 1]}
    )
    fig.subplots_adjust(left=0.177, right=0.953, top=0.694, bottom=0.19, wspace=0.19)
    fig.text(
        0.03,
        0.907,
        "Does detecting a persistent error protect delivery?",
        fontsize=20,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.031,
        0.85,
        "CPU simulation    /    40 paired days per change    /    "
        "four-hour windows    /    eight simulated workers",
        fontsize=11,
        color=MUTED,
    )
    for ax in (left, right):
        ax.spines[:].set_visible(False)
        ax.set_axisbelow(True)
        ax.set_ylim(len(CASES) - 0.5, -0.5)
        ax.tick_params(length=0, colors=INK, labelsize=10, pad=7)
        ax.grid(axis="x", color="#d8e3e7", linewidth=0.7)
        for y in [1, 3, 5]:
            ax.axhspan(y - 0.5, y + 0.5, facecolor="#f1f5f6", zorder=-1)
    left.set_title(
        "Days meeting the full response test",
        loc="left",
        fontsize=12,
        weight="bold",
        color=INK,
        pad=35,
    )
    left.axvline(30, color=INK, linestyle="--", linewidth=1)
    for policy, offset, color, label in (
        ("selective", -0.19, GRAY, "0.75 alone"),
        ("persistent", 0.19, TEAL, "0.75 + two same-direction misses"),
    ):
        values = [int(data[k, policy]["response_days"]) for k in CASES]
        bars = left.barh(
            [y + offset for y in range(len(CASES))], values, 0.31, color=color, label=label
        )
        left.bar_label(bars, padding=3, fontsize=9.5, color=INK)
    left.set_xlim(0, 43)
    left.set_xticks([0, 10, 20, 30, 40])
    left.set_yticks(range(len(CASES)), CASES.values())
    left.legend(
        loc="lower left",
        bbox_to_anchor=(-0.024, 1),
        frameon=False,
        ncol=2,
        fontsize=9.5,
        handlelength=1.05,
        labelcolor=INK,
    )
    left.set_xlabel("Days out of 40    /    30 required", color=MUTED, labelpad=11)
    right.set_title(
        "Delivery with the two-miss rule vs reactive",
        loc="left",
        fontsize=12,
        weight="bold",
        color=INK,
        pad=35,
    )
    right.set_yticks([])
    right.axvline(-2, color=INK, linestyle="--", linewidth=1)
    right.axvline(0, color="#8699a6", linewidth=0.8)
    gaps = []
    for field, offset, shape, title in (
        ("interactive", -0.17, "o", "Interactive"),
        ("urgent", 0.17, "D", "Urgent"),
    ):
        values = [float(data[k, "persistent"][field + "_vs_ref_pp"]) for k in CASES]
        gaps.extend(values)
        for y, v in enumerate(values):
            color = RUST if v < -2 else TEAL
            right.scatter(v, y + offset, marker=shape, s=40, color=color, zorder=3)
            right.annotate(
                f"{v:+.2f}",
                (v, y + offset),
                xytext=(-7 if v < 0 else 7, 0),
                textcoords="offset points",
                color=color,
                fontsize=9.5,
                ha="right" if v < 0 else "left",
                va="center",
            )
        right.scatter([], [], marker=shape, s=40, color=INK, label=title)
    span = max(max(gaps), 0) - min(min(gaps), -2)
    right.set_xlim(min(min(gaps), -2) - span * 0.17, max(max(gaps), 0) + span * 0.20)
    right.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
    right.legend(
        loc="lower left",
        bbox_to_anchor=(-0.03, 1),
        frameon=False,
        ncol=2,
        fontsize=9.5,
        handlelength=1,
        labelcolor=INK,
    )
    right.set_xlabel("Percentage points    /    minimum −2 per tier", color=MUTED, labelpad=11)
    fig.text(
        0.031,
        0.042,
        "A response requires timely entry, coverage through the last interval and recovery. "
        "Orange marks a tier below its delivery floor.",
        fontsize=10,
        color=MUTED,
    )
    fig.savefig(root / "tier-errors.png", dpi=140, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
