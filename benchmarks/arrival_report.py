"""Reconcile Phase 21 fixed-response waves and score per-ID differences."""

import argparse
import gzip
import json
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

from arrival_trial import BLOCKS, PATHS, SEEDS, SPANS, WIDTH, design, validate
from fleet_calibration import sha
from fleet_report import write
from overhead_cases import LIMITS, require
from overhead_report import Q, quant
from report import percentile

BASE = Path("results/2026-12-14-l4-gateway-overhead/provenance.json")
STAGES = ("lag", "outbound", "responder", "inbound")
TIMES = ("ttft", "completion", *STAGES)


def peak(rows):
    events = [(t, delta) for r in rows for t, delta in ((r["start"], 1), (r["finish"], -1))]
    active = high = 0
    for _, delta in sorted(events):
        active += delta
        high = max(high, active)
        require(active >= 0, "Invalid concurrency")
    require(active == 0, "Incomplete wave")
    return high


def measure(data, rep, block, span, path):
    rows = []
    end = data["start"]
    for job, row, obs, relay in validate(data, rep, block, span, path):
        stamps = [t for t, _ in row["events"]]
        ttft = stamps[0] - row["at"]
        duration = row["finish"] - row["at"]
        limit = LIMITS[job["kind"]]
        end = max(end, row["finish"], obs["end"], relay["closed"] if relay else 0)
        rows.append(
            dict(
                seq=job["seq"],
                kind=job["kind"],
                lane=job["home"],
                offset=job["at"],
                sha=row["sha"],
                won=int(ttft <= limit["ttft_s"] and duration <= limit["completion_s"]),
                ttft=1000 * ttft,
                completion=1000 * duration,
                lag=1000 * (row["start"] - row["at"]),
                outbound=1000 * (obs["entered"] - row["start"]),
                responder=1000 * (obs["first"] - obs["entered"]),
                inbound=1000 * (stamps[0] - obs["first"]),
                gaps=[1000 * (b - a) for a, b in pairwise(stamps)],
            )
        )
    elapsed = end - data["start"]
    info = dict(
        rep=rep,
        block=block,
        span_ms=span,
        path=path,
        peak=peak(data["rows"]),
        seconds=elapsed,
        cpu_ms=data["trace"].get("cpu_ms"),
        wins=sum(r["won"] for r in rows),
        **quant(rows, "ttft"),
        **quant(rows, "completion"),
    )
    return rows, info


def subtract(forward, direct):
    identity = ("seq", "kind", "lane", "offset", "sha")
    for f, d in zip(forward, direct, strict=True):
        require(all(f[k] == d[k] for k in identity), "Different inputs within pair")
        delta = {k: f[k] - d[k] for k in TIMES}
        require(abs(sum(delta[k] for k in STAGES) - delta["ttft"]) < 1e-6, "Clock decomposition")
        yield {k: f[k] for k in identity[:-1]} | delta


def distribution(rows):
    return {label: v for k in TIMES for label, v in quant(rows, k).items()}


def delivery(index, wavedata):
    for (rep, span, path), group in index.items():
        waves = wavedata[rep, span, path]
        elapsed = sum(w["seconds"] for w in waves)
        for kind in ("all", *LIMITS):
            rows = group if kind == "all" else [r for r in group if r["kind"] == kind]
            wins = sum(r["won"] for r in rows)
            yield dict(
                rep=rep,
                span_ms=span,
                path=path,
                kind=kind,
                offers=len(rows),
                wins=wins,
                fraction=wins / len(rows),
                seconds=elapsed,
                rate=wins / elapsed,
                prompt=528 * len(rows),
                output=8 * len(rows),
                gap_p95=percentile([v for r in rows for v in r["gaps"]], 0.95),
                peak_p50=percentile([w["peak"] for w in waves], 0.5) if kind == "all" else None,
                cpu_per_offer=sum(w["cpu_ms"] for w in waves) / len(rows)
                if path == "forward" and kind == "all"
                else None,
                **distribution(rows),
            )


def decision(summaries):
    """Apply thresholds to unrounded pooled statistics and each of the three repeats."""

    def half(rep):
        a, b = (summaries[rep, span]["ttft_p95"] for span in (0, 100))
        return a > 0 and b <= a / 2

    repeats = range(len(SEEDS))
    passing = sum(half(i) for i in repeats)
    timely = all(summaries["pooled", s]["all_timely"] for s in (0, 100))
    return dict(
        pooled_half=half("pooled"),
        repeats_half=passing,
        all_timely=timely,
        passed=timely and half("pooled") and passing >= 2,
    )


def reduce_capture(capture, dest):
    base = json.loads(BASE.read_bytes())
    for name in (
        "benchmarks/overhead_cases.py",
        "benchmarks/overhead_proxy.py",
        "benchmarks/overhead_trial.py",
        "benchmarks/overhead_report.py",
        "benchmarks/fleet_report.py",
        "benchmarks/report.py",
        "src/inference_lab/main.py",
        "src/inference_lab/admission.py",
        "experiments/overload.json",
    ):
        require(sha(Path(name)) == base["methodology_sha256"][name], "Method drift: " + name)
    expected = {f"waves-{i}.jsonl.gz" for i in range(len(SEEDS))}
    require({f.name for f in capture.glob("waves-*.jsonl.gz")} == expected, "Repeat inventory")
    pooled = defaultdict(list)
    waves = defaultdict(list)
    pairs = defaultdict(list)
    outputs = {"waves": [], "pairs": []}
    for rep in range(len(SEEDS)):
        last = 0
        with gzip.open(capture / f"waves-{rep}.jsonl.gz", "rt") as raw:
            matched = {}
            for line, (block, span, path) in zip(raw, design(rep), strict=True):
                data = json.loads(line)
                require(data["start"] >= last, "Overlapping waves")
                last = data["end"]
                rows, info = measure(data, rep, block, span, path)
                first = not matched
                info["first"] = int(first)
                outputs["waves"].append(info)
                matched[path] = rows
                for key in (rep, "pooled"):
                    pooled[key, span, path].extend(rows)
                    waves[key, span, path].append(info)
                if not first:
                    added = list(subtract(matched["forward"], matched["direct"]))
                    for row in added:
                        item = dict(
                            rep=rep, block=block, span_ms=span, first=next(iter(matched)), **row
                        )
                        outputs["pairs"].append(item)
                        for key in (rep, "pooled"):
                            pairs[key, span].append(item)
                    matched.clear()
            require(not matched, "Unpaired arm")
    outputs["delivery"] = list(delivery(pooled, waves))
    summaries = {}
    for (rep, span), rows in pairs.items():
        require(
            len(rows) == BLOCKS * WIDTH * (len(SEEDS) if rep == "pooled" else 1), "Pair inventory"
        )
        timely = all(r["won"] for p in PATHS for r in pooled[rep, span, p])
        summaries[rep, span] = dict(
            rep=rep, span_ms=span, pairs=len(rows), all_timely=timely, **distribution(rows)
        )
    for (rep, span), row in summaries.items():
        for q in Q:
            k = f"ttft_p{q}"
            count = sum(abs(summaries[i, span][k]) <= 5 for i in range(len(SEEDS)))
            row[f"within_p{q}"] = int(abs(row[k]) <= 5 and (rep != "pooled" or count >= 2))
    outputs["added"] = list(summaries.values())
    dest.mkdir(parents=True, exist_ok=True)
    for name, rows in outputs.items():
        write(dest / (name + ".csv"), rows)
    sources = [
        BASE,
        Path("plans/phase21-arrival-timing.md"),
        Path("benchmarks/arrival_trial.py"),
        Path("benchmarks/arrival_report.py"),
        Path("benchmarks/arrival_figure.py"),
    ]
    meta = dict(
        environment="local fixed responders",
        paid_workers=0,
        seeds=SEEDS,
        runtime=json.loads((capture / "runtime.json").read_bytes()),
        blocks_per_repeat=BLOCKS,
        spans_ms=SPANS,
        waves=len(outputs["waves"]),
        pairs=len(outputs["pairs"]),
        decision=decision(summaries),
        inputs={str(f): sha(f) for f in sources},
        capture={name: sha(capture / name) for name in sorted(expected | {"runtime.json"})},
        tables={name + ".csv": sha(dest / (name + ".csv")) for name in outputs},
    )
    (dest / "provenance.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(meta["decision"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    reduce_capture(args.capture, args.destination)
