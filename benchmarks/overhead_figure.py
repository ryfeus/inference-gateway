"""Plot signed latency percentiles and all-offer delivery for the isolated gateway."""

import csv
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch, Rectangle
from overhead_cases import PATHS, WIDTHS

INK = "#162f46"
SLATE = "#425f73"
TEAL = "#08786e"
BLUE = "#416c94"
RUST = "#bb4c21"
NAMES = ("Direct", "Forward", "Admit", "Track", "Route")
ENV = (("fixed", "Fixed replies"), ("live", "Two L4s"))


def pooled(path):
    with path.open() as f:
        return [r for r in csv.DictReader(f) if r["rep"] == "pooled"]


def header(fig, title, detail):
    fig.text(0.035, 0.933, title, fontsize=19, weight="bold", color=INK)
    fig.text(0.036, 0.885, detail, color=SLATE, fontsize=10.5)


def matrix(root):
    rows = {
        (r["environment"], r["mode"], int(r["width"]), r["path"]): r
        for r in pooled(root / "added.csv")
        if r["control"] == "direct"
    }
    fig, ax = plt.subplots(figsize=(13.5, 8.55))
    fig.subplots_adjust(left=0.025, right=0.98, top=0.832, bottom=0.122)
    header(
        fig,
        "How much time does each path add before token one?",
        "Gateway minus direct in milliseconds   /   144 matched pairs per cell   /   "
        "Columns show percentiles of individual differences",
    )
    ax.set(xlim=(-3.2, 12.5), ylim=(13.2, -2.25))
    ax.axis("off")
    for i, name in enumerate(NAMES[1:]):
        origin = i * 3.13
        ax.text(origin + 1.5, -1.66, name, weight="bold", ha="center", color=INK, fontsize=12)
        for j, q in enumerate((50, 95, 99)):
            ax.text(origin + j + 0.5, -0.68, "p" + str(q), color=SLATE, ha="center", fontsize=10)
    ax.text(-1.5, -0.68, "Width", color=SLATE, ha="center")
    ax.text(-0.61, -0.68, "Prefix", color=SLATE, ha="center")
    for section, (env, label) in enumerate(ENV):
        top = section * 6.72
        ax.text(
            -3.06,
            top + 0.53,
            label.replace(" ", "\n"),
            ha="left",
            va="center",
            color=INK,
            weight="bold",
            fontsize=11,
        )
        for i, width in enumerate(WIDTHS):
            y = top + i * 2
            ax.text(-1.5, y + 0.94, str(width), ha="center", va="center", weight="bold", color=INK)
            if i:
                ax.plot([-1.8, 12.4], [y - 0.032, y - 0.032], lw=0.65, color="#c1d0d7")
            for k, mode in enumerate(("warm", "cold")):
                cy = y + k
                ax.text(-0.61, cy + 0.47, mode, ha="center", va="center", color=SLATE)
                for j, path in enumerate(PATHS[1:]):
                    r = rows[env, mode, width, path]
                    for col, q in enumerate((50, 95, 99)):
                        x = j * 3.13 + col
                        v = float(r[f"ttft_p{q}"])
                        ok = int(r[f"within_p{q}"])
                        bg, fg = (
                            ("#d9eee8", "#005850")
                            if ok
                            else (("#f9dfcf", "#8b3315") if v > 5 else ("#e6edf3", "#294c6e"))
                        )
                        ax.add_patch(
                            Rectangle((x, cy), 0.975, 0.938, facecolor=bg, edgecolor="none")
                        )
                        number = (
                            f"{v:+.2f}"
                            if abs(v) < 10
                            else f"{v:+.1f}"
                            if abs(v) < 100
                            else f"{v:+.0f}"
                        )
                        ax.text(
                            x + 0.486,
                            cy + 0.47,
                            number,
                            ha="center",
                            va="center",
                            fontsize=9.4,
                            color=fg,
                        )
    fig.legend(
        handles=[
            Patch(color=c, label=t)
            for c, t in (
                ("#d9eee8", "Within ±5 ms pooled and in at least two repeats"),
                ("#f9dfcf", "Over +5 ms pooled"),
                ("#e6edf3", "Other results outside the rule"),
            )
        ],
        loc="lower left",
        bbox_to_anchor=(0.03, 0.057),
        ncol=3,
        frameon=False,
        fontsize=9.7,
    )
    fig.text(
        0.036,
        0.029,
        "All matched requests were admitted to the same host as direct. "
        "Negative values mean the gateway path delivered first.",
        fontsize=9.7,
        color=SLATE,
    )
    fig.savefig(root / "latency.png", dpi=145)
    plt.close(fig)


def outcomes(root):
    data = {
        (r["environment"], r["path"]): r
        for r in pooled(root / "delivery.csv")
        if r["mode"] == "active" and r["kind"] == "all"
    }
    fields = (
        ("wins", "On time", TEAL),
        ("late", "Late", BLUE),
        ("refused", "Refused", "#a74223"),
        ("timeouts", "Queue timeout", "#e2ae50"),
    )
    fig, axes = plt.subplots(1, 2, figsize=(12, 6.5))
    fig.subplots_adjust(left=0.113, right=0.966, top=0.736, bottom=0.194, wspace=0.35)
    header(
        fig,
        "What reached the caller during two bursts?",
        "Three repeats   /   144 offers per path   /   Eight active and eight waiting slots "
        "from admission control onward",
    )
    for ax, (env, title) in zip(axes, ENV, strict=True):
        ax.set_title(title, loc="left", weight="bold", fontsize=12, color=INK, pad=14)
        ax.set(xlim=(0, 144), ylim=(4.55, -0.55))
        ax.set_yticks(range(5), NAMES)
        ax.set_xticks(range(0, 145, 24))
        ax.tick_params(axis="both", colors=SLATE, length=0, pad=6)
        for spine in ax.spines.values():
            spine.set_visible(False)
        for i, path in enumerate(PATHS):
            r = data[env, path]
            start = 0
            for field, _, color in fields:
                count = int(r["valid"]) - int(r["wins"]) if field == "late" else int(r[field])
                if not count:
                    continue
                ax.barh(i, count, left=start, color=color, height=0.61)
                if count >= 10:
                    ax.text(
                        start + count / 2,
                        i,
                        str(count),
                        ha="center",
                        va="center",
                        weight="bold",
                        color=INK if field == "timeouts" else "white",
                        fontsize=10,
                    )
                start += count
    fig.legend(
        handles=[
            Patch(color=c, label=t)
            for field, t, c in fields
            if field != "late" or any(int(r["valid"]) > int(r["wins"]) for r in data.values())
        ],
        loc="lower left",
        bbox_to_anchor=(0.031, 0.054),
        frameon=False,
        ncol=4,
        fontsize=10,
    )
    fig.text(
        0.036,
        0.024,
        "The active test keeps refusals, timeouts and late completions "
        "in the denominator. Direct and forward have no application slot cap.",
        color=SLATE,
        fontsize=9.4,
    )
    fig.savefig(root / "outcomes.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    matrix(Path(sys.argv[1]))
    outcomes(Path(sys.argv[1]))
