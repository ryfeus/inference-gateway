"""Plot the response criterion and interactive deadlines from public Phase 18D data."""

import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

INK = "#162e40"
MUTED = "#496476"
GREEN = "#03786b"
ORANGE = "#b84021"


def render(root):
    with (root / "summary.csv").open() as f:
        counts = {(r["scenario"], r["policy"]): r["response_days"] for r in csv.DictReader(f)}
    with (root / "tiers.csv").open() as f:
        delivery = {
            r["policy"]: float(r["attainment_pct"])
            for r in csv.DictReader(f)
            if (r["scenario"], r["pool"], r["scope"])
            == ("interactive_one", "interactive", "window")
        }
    fig, (events, rates) = plt.subplots(1, 2, figsize=(12.8, 5.65))
    fig.subplots_adjust(left=0.155, right=0.96, top=0.66, bottom=0.16, wspace=0.54)
    fig.text(
        0.026,
        0.89,
        "A sustained miss can stay below the 15-minute trigger",
        fontsize=19,
        weight="bold",
        color=INK,
    )
    fig.text(
        0.027,
        0.8,
        "Phase 18D    /    40 paired days per case    /    four-hour changes"
        "    /    eight simulated L4s",
        fontsize=11.5,
        color=MUTED,
    )
    for ax in (events, rates):
        ax.spines[:].set_visible(False)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, colors=INK, labelsize=10, pad=6)
        ax.grid(axis="x", color="#e1e8ec", lw=0.8)
    events.set_title(
        "Days meeting the full response test",
        loc="left",
        weight="bold",
        color=INK,
        fontsize=12,
        pad=30,
    )
    cases = {
        "interactive_one": "Interactive +1",
        "urgent_one": "Urgent +1",
        "interactive_down": "Interactive −1",
        "interactive_two": "Interactive +2",
        "both_one": "Interactive, urgent +1",
        "mix": "Interactive +1, batch −1",
        "boundary": "Interactive +2, urgent +1",
    }
    events.axvline(30, color=MUTED, linestyle="--", lw=1)
    events.axhspan(5.5, 6.5, color="#edf5f4", zorder=-1)
    for key, offset, color, label in (
        ("selective", -0.19, ORANGE, "0.75"),
        ("fast", 0.19, INK, "0.50"),
    ):
        bars = events.barh(
            [i + offset for i in range(len(cases))],
            [int(counts[c, key]) for c in cases],
            0.32,
            color=color,
            label=label,
        )
        events.bar_label(bars, padding=3, color=color, fontsize=9)
    events.set_yticks(range(len(cases)), cases.values(), fontsize=9.5)
    events.set_xlim(0, 43)
    events.set_xticks([0, 10, 20, 30, 40])
    events.set_ylim(6.55, -0.55)
    events.legend(
        loc="lower left",
        bbox_to_anchor=(-0.02, 1),
        ncol=2,
        frameon=False,
        labelcolor=INK,
        handlelength=1.1,
    )
    events.set_xlabel("Days out of 40    /    30 required", labelpad=10, color=MUTED)
    rates.set_title(
        "Interactive offers meeting both deadlines",
        loc="left",
        weight="bold",
        color=INK,
        fontsize=12,
        pad=30,
    )
    rates.text(
        0,
        1.05,
        "Interactive +1 from 01:00 to 05:00",
        transform=rates.transAxes,
        color=MUTED,
        fontsize=10.5,
    )
    labels = {
        "static": "Fixed layout",
        "reactive": "Reactive",
        "fast": "15 min, 0.50",
        "hybrid": "30 min, 0.50",
        "selective": "15 min, 0.75",
        "forecast_joint": "Seasonal",
    }
    for i, key in enumerate(labels):
        color = {"selective": ORANGE, "reactive": GREEN, "fast": INK}.get(key, "#8cabb9")
        rates.barh(i, delivery[key], height=0.62, color=color)
        rates.text(delivery[key] + 1.5, i, f"{delivery[key]:.1f}%", va="center", color=INK)
    rates.set_yticks(range(len(labels)), labels.values())
    rates.invert_yaxis()
    rates.set_xlim(0, 114)
    rates.set_xticks(range(0, 101, 25))
    rates.xaxis.set_major_formatter(PercentFormatter(100))
    rates.set_xlabel("On-time share of 157,800 offers", labelpad=10, color=MUTED)
    fig.savefig(root / "persistent.png", dpi=140, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
