"""Phase 23 matched historical controls. Only counts with the same denominator."""

from collections import defaultdict
from pathlib import Path

from fleet_calibration import rows
from report import percentile
from route_cases import require

SERIAL = {
    "a": Path("results/2026-12-13-l4-residency/hot.csv"),
    "b": Path("results/2026-12-12-l4-routing/groups.csv"),
    "c": Path("results/2026-12-13-l4-failover/groups.csv"),
}


def pool_routes(groups):
    for (arm, order, policy, shock), samples in sorted(groups.items()):
        require(len(samples) == 3, "Missing paired routing repeat")
        items = [r for group, seconds in samples for r in group]
        require(len(items) == 768, "Mismatched regular offers")
        seconds = sum(sec for _, sec in samples)
        wins = sum(i["won"] for i in items)
        served = [r for r in items if r["ok"]]
        yield dict(
            arm=arm,
            order=order,
            policy=policy,
            shock=shock,
            offers=len(items),
            wins=wins,
            seconds=seconds,
            rate=wins / seconds,
            rejected=len(items) - len(served),
            computed=sum(r["prompt"] - r["hit"] for r in served),
            queue_p95_ms=percentile([r["queue"] for r in served], 0.95),
            submission_p95_ms=percentile([r["submitted"] - r["at"] for r in served], 0.95),
        )


def controls(t):
    old = {k: rows(path) for k, path in SERIAL.items()}

    def row(panel, label, fifo, batched, n):
        require(0 <= fifo <= n and 0 <= batched <= n, "Mismatched historical counts")
        return dict(panel=panel, measure=label, fifo=fifo, batched=batched, denominator=n)

    for arm, label in (("hold", "GPU hold"), ("refresh", "Refresh")):
        a = [r for r in old["a"] if r["query"] == "high" and r["arm"] == arm]
        (b,) = [r for r in t["first_returns"] if r["arm"] == arm]
        require(len(a) == 9, "Wrong residency baseline")
        yield row("A", label + " hits", sum(r["full_local"] == "True" for r in a), b["hits"], 9)
        yield row(
            "A", label + " by 5 s", sum(float(r["ttft_s"]) <= 5 for r in a), b["first_deadlines"], 9
        )
    for policy, shock, label in (
        ("remaining", "clean", "Clean"),
        ("remaining", "cold", "One misplacement"),
        ("remaining", "delay", "Matched delay"),
        ("guard", "cold", "Guard"),
    ):

        def subset(records, policy=policy, shock=shock):
            return [
                r
                for r in records
                if r["arm"] == "tight"
                and r["order"] == "cycle"
                and r["policy"] == policy
                and r["shock"] == shock
            ]

        a, b = subset(old["b"]), subset(t["routing"])
        require(
            len(a) == len(b) == 3
            and sum(int(x["offered"]) for x in a) == 768
            and sum(x["offers"] for x in b) == 768,
            "Wrong cascade baseline",
        )
        yield row("B", label, sum(int(x["wins"]) for x in a), sum(x["wins"] for x in b), 768)
    for policy, busy, field, label in (
        ("wait", 0, "target_won", "Wait, idle"),
        ("cold", 0, "target_won", "Cold, idle"),
        ("cold", 4, "target_won", "Cold, busy 8K"),
        ("cold", 4, "existing_wins", "Existing, busy 8K"),
    ):

        def select(records, policy=policy, busy=busy):
            return [
                r
                for r in records
                if int(r["depth"]) == 5
                and r["policy"] == policy
                and r["fault"] in ("429", "503", "saturation")
                and int(r["busy"]) == busy
                and (not busy or int(r["prefix"]) == 8192)
                and r.get("mode", "base") == "base"
            ]

        a, b = select(old["c"]), select(t["failover"])
        require(len(a) == len(b) == (9 if busy else 18), "Wrong refusal baseline")
        n = len(a)
        if field == "existing_wins":
            n = sum(int(r["existing_offers"]) for r in a)
            require(n == sum(r["existing_offers"] for r in b) == 180, "Wrong unrelated denominator")
        yield row("C", label, sum(int(x[field]) for x in a), sum(x[field] for x in b), n)


def figure(t, dest):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    fig, axes = plt.subplots(1, 3, figsize=(14, 4.1))
    colors = {"fifo": "#9d5030", "batched": "#086b6a"}
    panels = defaultdict(list)
    for r in t["serial"]:
        panels[r["panel"]].append(r)
    for ax, group, title in zip(
        axes,
        panels.values(),
        ("A    First hot return", "B    Cyclic routing", "C    After refusal"),
        strict=True,
    ):
        for field, dy in (("fifo", 0.17), ("batched", -0.17)):
            values = [r[field] / r["denominator"] for r in group]
            bars = ax.barh([3 - i + dy for i in range(4)], values, height=0.29, color=colors[field])
            ax.bar_label(
                bars,
                labels=[f"{r[field]}/{r['denominator']}" for r in group],
                fontsize=9,
                padding=4,
            )
        ax.set_yticks([3, 2, 1, 0], [r["measure"] for r in group], fontsize=9)
        ax.set_title(title, loc="left", fontweight="bold", pad=12, fontsize=12)
        ax.set_xlim(0, 1.47)
        ax.set_xticks([0, 0.5, 1], ["0%", "50%", "100%"], fontsize=9)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#d2dbde", linewidth=0.8)
        ax.tick_params(length=0, pad=5)
        ax.spines[:].set_visible(False)
    fig.legend(
        handles=[
            Patch(color=color, label=label)
            for color, label in zip(
                colors.values(), ["Single-request FIFO", "Continuous batching"], strict=True
            )
        ],
        ncol=2,
        frameon=False,
        loc="lower center",
    )
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    fig.savefig(dest / "batching.png", dpi=160)
    plt.close(fig)
