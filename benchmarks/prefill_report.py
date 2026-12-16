"""Reduce monotonic token traces to paired per-repeat prefill/decode measurements."""

import argparse
import csv
import json
import os
import statistics
from itertools import pairwise
from pathlib import Path

from prefill_contention import CFG, label
from report import percentile, summarize, track


def read(path):
    return json.loads(path.read_text())


def times(row):
    return [(row["start_s"] + e["ms"] / 1000, len(e["ids"])) for e in row["events"] if e["ids"]]


def token_gaps(rows, start, end):
    """Full delivery gaps intersecting the window, including stalls across either boundary."""
    singles, deliveries = [], []
    coalesced = 0
    for row in rows:
        events = times(row)
        for (a, na), (b, nb) in pairwise(events):
            if b > start and a < end:
                gap = 1000 * (b - a)
                deliveries.append(gap)
                if na == 1 and nb == 1:
                    singles.append(gap)
                else:
                    coalesced += 1
    if not singles:
        raise ValueError("No single-token intervals intersect the window")
    return {
        "p50_ms": percentile(singles, 0.5),
        "p95_ms": percentile(singles, 0.95),
        "p99_ms": percentile(singles, 0.99),
        "max_gap_ms": max(deliveries),
        "single_gaps": len(singles),
        "coalesced_gaps": coalesced,
    }


def load_case(root, n, rep, condition):
    d = root / f"c{n}-r{rep}-{condition}"
    return read(d / "group.json"), read(d / "streams.json")


def summarize_repeat(root, engine, n, rep):
    group, mixed = load_case(root, n, rep, "mixed")
    quiet_group, quiet = load_case(root, n, rep, "quiet")
    _, solo = load_case(root, 0, rep, "solo")
    for role, reference in (("incumbents", quiet), ("arrivals", solo)):
        if [r["input_sha256"] for r in mixed[role]] != [r["input_sha256"] for r in reference[role]]:
            raise ValueError(f"Unmatched {role} requests in {root}")
    starts = [r["start_s"] for r in mixed["arrivals"]]
    firsts = [times(r)[0][0] for r in mixed["arrivals"]]
    start = group["release_s"]
    duration = max(firsts) - start
    qstart = quiet_group["release_s"]
    active = mixed["incumbents"]
    if any(
        sum(k for t, k in times(row) if t <= start) < CFG["release_after_tokens"] for row in active
    ):
        raise ValueError("The release barrier opened early")
    measurements = {
        "mode": label(engine),
        "chunked": engine["chunked"],
        "budget": engine["budget"],
        "slots": engine["slots"],
        "incumbents": n,
        "repeat": rep,
        "burst_ttft_p50_ms": percentile([r["ttft_ms"] for r in mixed["arrivals"]], 0.5),
        "burst_ttft_p95_ms": percentile([r["ttft_ms"] for r in mixed["arrivals"]], 0.95),
        "solo_ttft_p50_ms": percentile([r["ttft_ms"] for r in solo["arrivals"]], 0.5),
        "solo_ttft_p95_ms": percentile([r["ttft_ms"] for r in solo["arrivals"]], 0.95),
        "first_to_last_dispatch_ms": 1000 * (max(starts) - min(starts)),
        "prefill_window_ms": 1000 * duration,
        "live_at_first_ttft": sum(times(r)[-1][0] > min(firsts) for r in active),
        "live_at_last_ttft": sum(times(r)[-1][0] > max(firsts) for r in active),
        "quiet_live_at_window_end": sum(
            times(r)[-1][0] > qstart + duration for r in quiet["incumbents"]
        ),
        "preemptions": group["preemptions"],
        "computed_prompt_tokens": group["computed_tokens"],
        "expected_prompt_tokens": group["prompt_tokens"],
        "cache_hits": group["local_hits"] + group["external_hits"],
    }
    for name, rows, left in [("mixed", active, start), ("quiet", quiet["incumbents"], qstart)]:
        for k, value in token_gaps(rows, left, left + duration).items():
            measurements[f"{name}_{k}"] = value
    measurements["paired_tbt_p95_ratio"] = (
        measurements["mixed_p95_ms"] / measurements["quiet_p95_ms"]
    )
    return measurements


def aggregate(rows):
    summary = []
    for e in CFG["engines"]:
        for n in e["incumbents"]:
            selected = [r for r in rows if r["mode"] == label(e) and r["incumbents"] == n]
            if len(selected) != CFG["repeats"]:
                raise ValueError(f"Incomplete measurements for {label(e)} / {n}")
            row = {k: selected[0][k] for k in ("mode", "chunked", "budget", "slots", "incumbents")}
            row["repeats"] = len(selected)
            for key in selected[0]:
                if key not in row and key != "repeat":
                    row[key] = statistics.median(r[key] for r in selected)
            summary.append(row)
    return summary


def write_csv(path, rows):
    with path.open("w", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def plot(out, summary):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, LogLocator

    rows = sorted(
        (r for r in summary if r["slots"] == 8 and r["incumbents"] == 4),
        key=lambda r: (not r["chunked"], r["budget"]),
    )
    fig, ax = plt.subplots(figsize=(8.5, 5.1), layout="constrained")
    enabled = [r for r in rows if r["chunked"]]
    ax.plot(
        [r["burst_ttft_p95_ms"] / 1000 for r in enabled],
        [r["mixed_p95_ms"] for r in enabled],
        color="#146477",
        marker="o",
        label="Chunked prefill",
    )
    for r in rows:
        x, y = r["burst_ttft_p95_ms"] / 1000, r["mixed_p95_ms"]
        if not r["chunked"]:
            ax.scatter([x], [y], s=62, marker="s", color="#a6470b", label="Chunking disabled")
        left = r["budget"] in (2048, 4096)
        ax.annotate(
            f"{r['budget']:,}",
            (x, y),
            xytext=(-6 if left else 6, 5 if r["chunked"] else -13),
            ha="right" if left else "left",
            textcoords="offset points",
            fontsize=9,
        )
    ax.set_xlabel("Incoming burst p95 time to first token (seconds)")
    ax.set_ylabel("Incumbent p95 time between tokens (ms)")
    ax.set_yscale("log")
    ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5)))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    ax.grid(alpha=0.2)
    ax.margins(x=0.16, y=0.18)
    ax.legend(frameon=False)
    fig.savefig(out / "ttft-vs-tbt.png", dpi=160)
    plt.close(fig)


def plot_streams(archive, out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    examples = [
        ("chunked-b512-s8", "512 · chunked"),
        ("unchunked-b16384-s8", "16,384 · disabled"),
        ("chunked-b16384-s8", "16,384 · chunked"),
    ]
    fig, ax = plt.subplots(figsize=(9, 3.8), layout="constrained")
    for position, (mode, _) in enumerate(examples):
        group, rows = load_case(archive / mode, 4, 1, "mixed")
        release = group["release_s"]
        firsts = [times(row)[0][0] - release for row in rows["arrivals"]]
        end = max(firsts)
        deliveries = [
            t - release for t, _ in times(rows["incumbents"][0]) if -0.20 <= t - release <= end
        ]
        y = len(examples) - position
        ax.hlines(y, -0.20, end, color="#d9e2e2", linewidth=1)
        ax.vlines(deliveries, y - 0.13, y + 0.13, color="#146477", linewidth=1.25)
        # Stagger the four markers vertically so simultaneous first tokens stay visible.
        ax.scatter(firsts, [y + 0.19 + i * 0.075 for i in range(4)], s=23, color="#a6470b")
    ax.axvline(0, color="#616161", linestyle="--", linewidth=1)
    ax.set_yticks([3, 2, 1], [name for _, name in examples])
    ax.tick_params(axis="y", length=0)
    ax.set_xlabel("Seconds from release of the four long prompts")
    ax.set_ylim(0.55, 3.67)
    ax.grid(axis="x", alpha=0.15)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.legend(
        handles=[
            Line2D(
                [],
                [],
                marker="|",
                markersize=12,
                linestyle="",
                color="#146477",
                label="Existing stream delivered a token",
            ),
            Line2D(
                [],
                [],
                marker="o",
                markersize=5,
                linestyle="",
                color="#a6470b",
                label="Incoming prompt delivered its first token",
            ),
        ],
        loc="lower left",
        bbox_to_anchor=(0, 1),
        frameon=False,
        ncol=2,
    )
    fig.savefig(out / "stream-timeline.png", dpi=160)
    plt.close(fig)


def baseline_rows(archive, rows):
    with Path("results/2026-12-09-l4/summary.csv").open() as f:
        phase1 = list(csv.DictReader(f))
    result = []
    for file in sorted(archive.glob("calibration-*/group.json")):
        current = summarize(file.parent)
        old = [
            r
            for r in phase1
            if r["workload"] == "fixed"
            and int(r["prompt_words"]) == current["prompt_words"]
            and int(r["concurrency"]) == current["concurrency"]
        ]
        assert old and current["failures"] == 0
        for metric in ["ttft_ms_p95", "output_tps", "client_single_token_gap_ms_p50"]:
            result.append(
                dict(
                    baseline="Phase 1",
                    workload=file.parent.name,
                    metric=metric,
                    historical=statistics.median(float(r[metric]) for r in old),
                    current=current[metric],
                )
            )
    with Path("results/2026-12-09-l4-prefix-cache/prefix-cache.csv").open() as f:
        phase2 = [
            r
            for r in csv.DictReader(f)
            if r["mode"] == "off"
            and int(r["prefix_tokens"]) == CFG["burst_prefix_tokens"]
            and r["stage"] == "resident-c4"
        ]
    old = statistics.median(float(r["ttft_ms_median"]) for r in phase2)
    for r in rows:
        if r["incumbents"] == 4:
            result.append(
                dict(
                    baseline="Phase 2",
                    workload=r["mode"],
                    metric="solo_ttft_p50_ms",
                    historical=old,
                    current=r["solo_ttft_p50_ms"],
                )
            )
    return result


def render(archive, out):
    rows = [
        summarize_repeat(archive / label(e), e, n, r)
        for e in CFG["engines"]
        for n in e["incumbents"]
        for r in range(CFG["repeats"])
    ]
    summary = aggregate(rows)
    out.mkdir(exist_ok=True, parents=True)
    write_csv(out / "repeats.csv", rows)
    write_csv(out / "summary.csv", summary)
    write_csv(out / "baselines.csv", baseline_rows(archive, summary))
    plot(out, summary)
    plot_streams(archive, out)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    summary = render(args.archive, args.output or args.archive)
    if args.output is None:
        for row in summary:
            track(
                args.archive,
                f"phase3-{row['mode']}-c{row['incumbents']}",
                row,
                {
                    "model_revision": os.environ["GEN_REV"],
                    "mode": row["mode"],
                    "incumbents": row["incumbents"],
                },
            )
    print(f"{len(summary)} workload configurations summarized.")
