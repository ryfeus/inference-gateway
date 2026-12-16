"""Plot comparable latency and service measurements from the portable Phase 14 tables."""

import argparse
import csv
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt
from report import track

LABELS = {
    "balanced": "Round robin",
    "tuned": "Tuned replicas",
    "split": "Split BF16",
    "fp8": "Split FP8",
}
INK = "#162D45"
COLORS = ["#516A85", "#254362", "#087765", "#CE692E"]


def plot(dest, tracking):
    with (dest / "runs.csv").open() as f:
        runs = list(csv.DictReader(f))
    fig, axes = plt.subplots(2, 2, figsize=(11.6, 6.8))
    fig.subplots_adjust(left=0.13, right=0.97, bottom=0.13, top=0.78, wspace=0.51, hspace=0.5)
    fig.text(0.035, 0.915, "Prefill and decode on two L4s", weight="bold", fontsize=21, color=INK)
    fig.text(
        0.035,
        0.855,
        "Bars show the median of three trials. Dots mark the individual trials.",
        color=INK,
        fontsize=11,
    )
    for ax, (title, group, key, scale) in zip(
        axes.flat,
        [
            ("Active streams · p95 token gap (ms)", "burst", "p95_ms", 1),
            ("New arrivals · p95 first token (s)", "burst", "p95_first_ms", 0.001),
            ("New arrivals · p95 token 1 to 2 (ms)", "burst", "p95_second_gap_ms", 1),
            ("Mixed load · useful output tokens/s", "mixed", "useful_tps", 1),
        ],
        strict=True,
    ):
        ax.set_title(title, loc="left", color=INK, fontsize=12, pad=10, weight="bold")
        bound = 0
        for i, (arm, color) in enumerate(zip(LABELS, COLORS, strict=True)):
            x = [float(r[key]) * scale for r in runs if r["arm"] == arm and r["group"] == group]
            bound = max(bound, *x)
            ax.barh(i, median(x), height=0.52, color=color, alpha=0.82)
            ax.scatter(
                x,
                [i - 0.11, i, i + 0.11],
                s=18,
                color=INK,
                edgecolors="white",
                linewidth=0.6,
                zorder=3,
            )
            ax.annotate(
                f"{median(x):,.2f}",
                (max(x), i),
                xytext=(6, 0),
                textcoords="offset points",
                ha="left",
                va="center",
                fontsize=10,
                color=INK,
            )
        ax.set_yticks(range(4), LABELS.values())
        ax.set_ylim(3.5, -0.5)
        ax.set_xlim(0, bound * 1.33)
        ax.spines[:].set_visible(False)
        ax.grid(axis="x", alpha=0.18)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, labelcolor=INK, labelsize=9, pad=5)
    fig.text(
        0.035,
        0.035,
        "The burst adds four 8,208-token prompts to four active streams. "
        "Mixed load counts only responses meeting both deadlines.",
        fontsize=10,
        color=INK,
    )
    fig.savefig(dest / "split.png", dpi=150)
    plt.close(fig)
    if tracking:
        tracking.mkdir(parents=True, exist_ok=True)
        for arm in LABELS:
            for rep in range(3):
                metrics = {
                    r["group"] + "_" + k: float(v)
                    for r in runs
                    if r["arm"] == arm and r["repeat"] == str(rep)
                    for k, v in r.items()
                    if k not in ("arm", "repeat", "group") and v
                }
                track(tracking, f"phase14-{arm}-{rep}", metrics, dict(arm=arm, repeat=rep))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--tracking", type=Path)
    args = parser.parse_args()
    plot(args.dest, args.tracking)
