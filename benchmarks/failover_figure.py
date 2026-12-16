"""Illustrate the measured tradeoff between target latency and total useful delivery."""

import csv
import sys
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt

SLATE = "#68798a"
BLUE = "#315b9a"
TEAL = "#047c70"
RUST = "#b74d19"
INK = "#142f46"
MUTED = "#41586b"
POLICIES = [
    ("reject", "Reject", SLATE),
    ("wait", "Wait and retry", BLUE),
    ("warm", "Warm fallback", TEAL),
    ("cold", "Cold fallback", RUST),
]


def plot(root):
    with (root / "groups.csv").open() as f:
        groups = [r for r in csv.DictReader(f) if r["fault"] in ("saturation", "429", "503")]
    plt.rcParams.update(
        {
            "font.size": 10,
            "text.color": INK,
            "axes.titlecolor": INK,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            **{f"axes.spines.{k}": False for k in ("top", "right", "left", "bottom")},
        }
    )
    fig, axes = plt.subplots(1, 2, figsize=(12.1, 8.15))
    fig.subplots_adjust(left=0.227, right=0.973, bottom=0.13, top=0.775, wspace=0.155)
    fig.text(0.032, 0.93, "When does switching replicas help?", fontsize=20, weight="bold")
    fig.text(
        0.033,
        0.882,
        "Two L4s   /   3 repeats each of saturation, 429 and 503   /   "
        "9 target requests per policy per row",
        color=MUTED,
        fontsize=11,
    )
    labels = []
    for col, ax in enumerate(axes):
        ax.set_title(
            ["Median target first token (s)", "Timely correct answers per second"][col],
            weight="bold",
            loc="left",
            fontsize=12,
            pad=12,
        )
        ax.set_axisbelow(True)
        ax.set_ylim(7.55, -0.55)
        ax.set_xlim(0, 6.65 if not col else 5.4)
        ax.tick_params(length=0, pad=7)
        ax.grid(axis="x", color="#e5ebf0")
        for y in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5):
            ax.axhline(y, lw=1.5 if y == 3.5 else 0.6, color="#92a9b9" if y == 3.5 else "#dce5eb")
        if not col:
            ax.axvspan(5, 6.65, color="#fff3eb", zorder=-1)
            ax.axvline(5, color=RUST, linestyle="--", lw=1)
    for index, (prefix, depth, busy) in enumerate(
        (p, d, b) for p in (1024, 8192) for d in (1, 5) for b in (0, 4)
    ):
        state = "busy" if busy else "idle"
        labels.append(f"{prefix // 1024}K     /     {depth} ahead     /     {state}")
        for j, (policy, label, color) in enumerate(POLICIES):
            selected = [
                r
                for r in groups
                if (int(r["prefix"]), int(r["depth"]), int(r["busy"]), r["policy"])
                == (prefix, depth, busy, policy)
            ]
            if len(selected) != 9:
                raise ValueError("Incomplete paired comparison")
            rate = sum(int(r["wins"]) for r in selected) / sum(
                float(r["seconds"]) for r in selected
            )
            pos = index + 0.2 * (j - 1.5)
            axes[1].barh(pos, rate, height=0.155, color=color, label=label if not index else None)
            axes[1].text(rate + 0.07, pos, f"{rate:.2f}", color=color, va="center", fontsize=9)
            if j:
                latency = median(float(r["target_ttft_ms"]) for r in selected) / 1000
                y = index + 0.256 * (j - 2)
                axes[0].plot([0, latency], [y, y], color=color, alpha=0.55, lw=2)
                axes[0].scatter(latency, y, s=31, color=color, zorder=4)
                axes[0].text(
                    latency + 0.15, y, f"{latency:.2f}", color=color, va="center", fontsize=9
                )
    axes[0].set_yticks(range(8), labels)
    axes[1].set_yticks([])
    fig.text(0.033, 0.79, "Prefix  /  primary  /  fallback", color=INK, fontsize=10, weight="bold")
    fig.legend(
        *axes[1].get_legend_handles_labels(),
        loc="center left",
        bbox_to_anchor=(0.216, 0.84),
        ncols=4,
        columnspacing=2.2,
        frameon=False,
    )
    fig.text(
        0.033,
        0.056,
        "The dashed line marks the target's 5 s deadline. Rejected targets have no first token.",
        color=MUTED,
    )
    fig.text(
        0.033,
        0.026,
        "A busy fallback has four blockers ahead. "
        "The rate includes both hosts and all traffic through the final drain.",
        color=MUTED,
    )
    fig.savefig(root / "failover.png", dpi=145)
    plt.close(fig)


def recovery(root):
    with (root / "timeline.csv").open() as f:
        data = [r for r in csv.DictReader(f) if r["busy"] == "4"]
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.82), sharey=True)
    fig.subplots_adjust(left=0.071, right=0.97, bottom=0.23, top=0.655, wspace=0.12)
    fig.text(
        0.035, 0.90, "What happened to callers already on the fallback?", fontsize=18, weight="bold"
    )
    fig.text(
        0.035,
        0.831,
        "Busy fallback   /   median seconds to first token for 18 requests per point",
        color=MUTED,
        fontsize=11,
    )
    for ax, n in zip(axes, (1024, 8192), strict=True):
        ax.set_title(f"{n // 1024}K target prefix", loc="left", fontsize=12, weight="bold", pad=10)
        ax.axvspan(8.5, 16.5, color="#f0f4f7")
        ax.axhline(5, color=SLATE, lw=1.3, ls="--")
        ax.set_xlim(0.5, 16.5)
        ax.set_ylim(0, 7.5)
        ax.set_xticks([1, 4, 8, 9, 12, 16], ["1", "4", "8", "1", "4", "8"])
        ax.set_yticks([0, 2, 4, 5, 6])
        ax.grid(axis="y", color="#d9e1e6", lw=0.65)
        ax.tick_params(length=0, pad=6)
        for x, label in ((0.25, "First sweep"), (0.75, "Return sweep")):
            ax.text(x, -0.21, label, ha="center", color=MUTED, transform=ax.transAxes)
        for policy, label, color in POLICIES[1:]:
            points = sorted(
                (int(r["at_ms"]), float(r["ttft50_ms"]) / 1000)
                for r in data
                if r["prefix"] == str(n) and r["policy"] == policy
            )
            ax.plot(
                range(1, 17),
                [y for _, y in points],
                color=color,
                marker="o",
                ms=4,
                lw=2,
                label=label,
            )
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="center left",
        bbox_to_anchor=(0.026, 0.766),
        ncols=3,
        frameon=False,
    )
    fig.text(
        0.035,
        0.04,
        "The dashed line marks 5 seconds. "
        "Both sweeps request the same eight records, first every 120 ms and then every 350 ms.",
        fontsize=9.5,
        color=MUTED,
    )
    fig.savefig(root / "recovery.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    plot(Path(sys.argv[1]))
    recovery(Path(sys.argv[1]))
