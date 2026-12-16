"""Plot the two live tests and the simulated effect of replacing selected inputs."""

import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt

INK = "#183449"
SLATE = "#48657a"
TEAL = "#007565"
RUST = "#ad482b"


def render(root):
    def rows(name):
        with (root / (name + ".csv")).open() as f:
            return list(csv.DictReader(f))

    errors = {
        (r["offset_ms"], r["condition"]): float(r["median_p95_ape"])
        for r in rows("validation")
        if r["step"] == "calibrated"
    }
    latency = {(r["rep"], r["span"]): float(r["added_ms_p95"]) for r in rows("timing")}
    gains = {
        (r["variant"], r["scenario"]): float(r["forecast_minus_policy_pp"])
        for r in rows("policies")
        if r["policy"] == "reactive"
    }
    fig, axes = plt.subplots(1, 3, figsize=(13, 5.7), gridspec_kw={"width_ratios": [1, 1, 1.3]})
    fig.subplots_adjust(left=0.067, right=0.98, bottom=0.26, top=0.70, wspace=0.42)
    fig.text(0.025, 0.90, "Which predictions held up on L4s?", weight="bold", size=20, color=INK)
    fig.text(
        0.025,
        0.83,
        "The first two panels use live replays. The third uses eight "
        "simulated workers with selected inputs replaced.",
        size=11,
        color=SLATE,
    )
    for ax, title in zip(
        axes, ("Decision latency", "Gateway forwarding", "Forecast vs. reactive"), strict=True
    ):
        ax.set_title(title, loc="left", color=INK, weight="bold", size=13, pad=15)
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=6, colors=SLATE)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dbe4e9", linewidth=0.8)
    a, b, c = axes
    a.set_ylabel("Median p95 prediction error (%)", color=SLATE)
    a.axhline(20, ls="--", color=RUST, lw=1.4)
    a.set_xticks(range(2), ["Shifted", "Simultaneous"])
    b.set_ylabel("p95 added first-token time (ms)", color=SLATE)
    b.set_xticks(range(3), ["0 ms", "25 ms", "100 ms"])
    b.set_xlabel("Arrival span", color=SLATE, labelpad=9)
    for ax, keys, data, series in [
        (a, ("shifted", "tie"), errors, ("5", "15", "30")),
        (b, ("0", "25", "100"), latency, ("0", "1", "2")),
    ]:
        vals = [data["pooled", k] for k in keys]
        ax.bar(range(len(keys)), vals, 0.54, color=TEAL, zorder=2)
        for i, key in enumerate(keys):
            dots = [data[x, key] for x in series]
            ax.scatter([i - 0.09, i, i + 0.09], dots, s=30, edgecolor="white", color=INK, zorder=3)
            ax.annotate(
                f"{vals[i]:.1f}",
                (i, max(*dots, vals[i])),
                xytext=(0, 8),
                textcoords="offset points",
                ha="center",
                color=INK,
                weight="bold",
            )
        lo, hi = ax.get_ylim()
        ax.set_ylim(min(lo, 0), hi * 1.2)
        ax.set_xlim(-0.6, len(keys) - 0.4)
    c.set_ylabel("Median score difference (points)", color=SLATE)
    c.axhline(0, color=SLATE, lw=0.9)
    c.set_xticks(range(4), ["Original", "Move\nonly", "Move +\ncold", "Move +\nretained"])
    for scenario, color, tag in (
        ("recurring", TEAL, "Recurring"),
        ("shift_6h", RUST, "Early peak"),
    ):
        y = [gains[k, scenario] for k in ("original", "delay", "cold", "retained")]
        c.plot(range(4), y, "o-", color=color, label=tag, lw=2)
        for i, v in enumerate(y):
            c.annotate(
                f"{v:+.1f}",
                (i, v),
                xytext=(0, 9 if v >= 0 else -16),
                textcoords="offset points",
                ha="center",
                color=color,
                weight="bold",
            )
    c.margins(y=0.23, x=0.12)
    c.legend(frameon=False, loc="center", fontsize=9, labelcolor=INK)
    fig.text(
        0.026,
        0.063,
        "Bars pool trials. Dots show individual hosts (left) or repeats (middle). "
        "The dashed line marks the 20% error target.",
        size=10,
        color=SLATE,
    )
    fig.savefig(root / "validation.png", dpi=155, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
