"""Validate the Phase 6 evidence matrix and export request, group and restore results."""

import argparse
import csv
import itertools
import json
import statistics
from pathlib import Path

from report import percentile

from knowledge import CFG, questions


def table(directory, name, rows):
    with (directory / name).open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def load(directory, name):
    return json.loads((directory / name).read_text())


def reduce(source, out):
    out.mkdir(parents=True, exist_ok=True)
    group_rows = []
    request_rows = []
    qs = {q["id"]: q for q in questions()}
    for model, mode, rep in itertools.product(
        ["generation", "hybrid"], ["rag", "pack"], range(CFG["repeats"])
    ):
        for stage, c in [("cold", 1), *(("seeded", c) for c in CFG["concurrency"])]:
            g = load(source, f"{model}-{mode}-{stage}-c{c}-r{rep}.json")
            rows = g["rows"]
            if len(rows) != len(qs) or {r["qid"] for r in rows} != set(qs):
                raise ValueError("Incomplete QA group")
            key = dict(model=model, mode=mode, stage=stage, concurrency=c, repeat=rep)
            if any(g[k] != v for k, v in key.items()):
                raise ValueError("Mislabeled QA group")
            ttft = [r["ttft_ms"] + r["prep_ms"] for r in rows]
            useful = [r for r in rows if r["slo"] and r["exact"]]
            in_tokens = sum(r["usage"]["prompt_tokens"] for r in rows)
            hits = sum(r["cached"] for r in rows)
            if stage == "cold" and hits:
                raise ValueError("Cache hits in a cold group")
            group_rows.append(
                dict(
                    **key,
                    requests=len(rows),
                    seconds=g["elapsed_s"],
                    useful=len(useful),
                    exact=sum(r["exact"] for r in rows) / len(rows),
                    f1=statistics.mean(r["f1"] for r in rows),
                    recall=statistics.mean(r["recall"] for r in rows if r["recall"] is not None),
                    precision=statistics.mean(
                        r["precision"] for r in rows if r["precision"] is not None
                    ),
                    cached=hits,
                    input_tokens=in_tokens,
                    hit_fraction=hits / in_tokens,
                    median_ttft_ms=statistics.median(ttft),
                    p95_ttft_ms=percentile(ttft, 0.95),
                    goodput_rpm=len(useful) * 60 / g["elapsed_s"],
                    slo_rpm=sum(r["slo"] for r in rows) * 60 / g["elapsed_s"],
                    useful_tps=sum(r["usage"]["completion_tokens"] for r in useful)
                    / g["elapsed_s"],
                    seed_requests=len(g["seeds"]),
                    seed_input_tokens=sum(r["usage"]["prompt_tokens"] for r in g["seeds"]),
                    seed_cached_tokens=sum(r["cached"] for r in g["seeds"]),
                    prime_s=sum(r["latency_ms"] for r in g["seeds"]) / 1000,
                )
            )
            for r in rows:
                request_rows.append(
                    dict(
                        **key,
                        qid=r["qid"],
                        docs=" ".join(r["docs"]),
                        gold=qs[r["qid"]]["answer"],
                        answer=r["text"],
                        exact=r["exact"],
                        f1=r["f1"],
                        slo=r["slo"],
                        ttft_ms=r["ttft_ms"] + r["prep_ms"],
                        e2e_ms=r["latency_ms"] + r["prep_ms"],
                        prep_ms=r["prep_ms"],
                        input_tokens=r["usage"]["prompt_tokens"],
                        output_tokens=r["usage"]["completion_tokens"],
                        cached=r["cached"],
                        prefix_tokens=r["prefix_tokens"],
                    )
                )
    restore = load(source, "document-restore.json")
    keys = {(r["qid"], r["order"], r["repeat"], r["mode"]) for r in restore}
    expected = set(
        itertools.product(
            [q for q in qs if q % 9 in (0, 1, 3, 8)],
            ["ranked", "reversed"],
            range(CFG["repeats"]),
            ["joint", "independent", "recompute-tail"],
        )
    )
    if keys != expected or len(keys) != len(restore):
        raise ValueError("Missing or duplicate restore observations")
    controls = {
        (r["qid"], r["order"], r["repeat"]): r["output_ids"]
        for r in restore
        if r["mode"] == "joint"
    }
    for r in restore:
        r["matches_joint_ids"] = r["output_ids"] == controls[r["qid"], r["order"], r["repeat"]]
        r["docs"] = " ".join(r["docs"])
        r["output_ids"] = " ".join(map(str, r["output_ids"]))
    table(out, "qa-groups.csv", group_rows)
    table(out, "qa-requests.csv", request_rows)
    table(out, "document-restore.csv", restore)
    replay = load(source, "phase5-replay.json")
    if len(replay) != 3:
        raise ValueError("Missing Phase 5 replay")
    table(
        out,
        "phase5-replay.csv",
        [
            dict(
                repeat=r["reference"]["repeat"],
                kind=r["reference"]["kind"],
                cached=r["measured"]["cached"],
                input_tokens=r["reference"]["input"],
                output_tokens=r["reference"]["output"],
                original_ttft_s=float(r["reference"]["first"]) - float(r["reference"]["dispatch"]),
                replay_ttft_s=r["measured"]["ttft_ms"] / 1000,
                original_e2e_s=float(r["reference"]["finish"]) - float(r["reference"]["dispatch"]),
                replay_e2e_s=r["measured"]["latency_ms"] / 1000,
            )
            for r in replay
        ],
    )
    table(
        out,
        "state-bytes.csv",
        [
            dict(model=m, tokens=int(n), **state)
            for m in ["generation", "hybrid"]
            for n, state in load(source, m + "-state-bytes.json").items()
        ],
    )


def plot_native(out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with (out / "qa-groups.csv").open() as file:
        groups = [g for g in csv.DictReader(file) if g["stage"] == "seeded"]
    fig, axes = plt.subplots(1, 2, figsize=(9, 4.5))
    series = [
        ("generation", "rag", "Qwen3 · RAG", "#256b95", "--", "o"),
        ("generation", "pack", "Qwen3 · pack", "#256b95", "-", "s"),
        ("hybrid", "rag", "Qwen3.5 · RAG", "#b25513", "--", "o"),
        ("hybrid", "pack", "Qwen3.5 · pack", "#b25513", "-", "s"),
    ]
    for axis, metric, title, unit in zip(
        axes,
        ("p95_ttft_ms", "goodput_rpm"),
        ("First-token latency", "Correct answers within both deadlines"),
        ("p95 TTFT (ms)", "Goodput (answers/min)"),
        strict=True,
    ):
        for model, mode, label, color, style, marker in series:
            xs = CFG["concurrency"]
            values = [
                [
                    float(g[metric])
                    for g in groups
                    if g["model"] == model and g["mode"] == mode and int(g["concurrency"]) == c
                ]
                for c in xs
            ]
            axis.plot(
                xs,
                [statistics.median(v) for v in values],
                style,
                marker=marker,
                label=label,
                color=color,
                linewidth=1.6,
            )
            for x, ys in zip(xs, values, strict=True):
                axis.scatter([x] * len(ys), ys, color=color, alpha=0.45, s=12)
        axis.set(
            xticks=CFG["concurrency"],
            xlabel="Concurrent clients",
            ylabel=unit,
            title=title,
            ylim=(0, None),
        )
        axis.grid(axis="y", alpha=0.2)
        axis.spines[["top", "right"]].set_visible(False)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=4, frameon=False)
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    fig.savefig(out / "seeded-qa.png", dpi=160, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--plot", action="store_true", help="also render the native QA curves")
    args = parser.parse_args()
    reduce(args.source, args.out)
    if args.plot:
        plot_native(args.out)
