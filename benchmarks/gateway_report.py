"""Verify paired source workloads and reduce per-offer outcomes without dropping refusals."""

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path
from statistics import median

from decision_cases import fingerprint
from decision_trial import validate
from gateway_trial import ORDERS, PORTS, WIDTHS, cases, prepare


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def percentile(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1] if values else None


def verify(record, samples):
    engine = record["engine"]
    check(math.isfinite(record["seconds"]) and record["seconds"] > 0, "Invalid duration")
    states = (
        list(dict.fromkeys(fingerprint(c["state"]) for c in samples)) if engine == "state" else []
    )
    check([c["state"] for c in record["cold"]] == states, "Cold registration mismatch")
    check(len(record["delete_ms"]) == len(states), "Deletion mismatch")
    if states:
        check(not record["cache"]["entries"] and not record["cache"]["leases"], "Registry leak")
    for case, row in zip(samples, record["rows"], strict=True):
        check(
            (case["name"], case["digest"], case["deadline"])
            == (row["name"], row["digest"], row["deadline_ms"]),
            "Fixture mismatch",
        )
        if engine != "state":
            check(row["request"] == fingerprint(prepare(engine, case, {})[1]), "Payload mismatch")
        else:
            payload = prepare(engine, case, {case["state"]: "unused"})[1]
            check(row["request"] == fingerprint(payload), "Question mismatch")
        check(0 <= row["ms"] <= record["seconds"] * 1000, "Invalid response time")
        check(row["status"] in (200, 429, 503, 504), "Unexpected HTTP outcome")
        check(row["done"] == (row["status"] == 200), "Incomplete response")
        if row["done"]:
            keys = list(case["question"]["criteria"])
            if engine == "chat":
                check(0 < row["ttft_ms"] <= row["ms"], "Invalid first token")
                check(row["choice"] is None or row["choice"] in keys, "Unknown choice")
            else:
                validate(row["choice"], dict(zip(keys, row["probabilities"], strict=True)), keys)
        else:
            check(row["choice"] is None, "Refusal has answer")
            if record["route"] == "gateway" and row["status"] in (429, 503):
                check(row["retry_after"], "Missing overload guidance")
        check(
            row["correct"] == (row["done"] and row["choice"] in case["acceptable"]),
            "Score mismatch",
        )


def summarize(records):
    rows = [r for record in records for r in record["rows"]]
    elapsed = sum(record["seconds"] for record in records)
    successful = [r for r in rows if r["done"]]
    latency = [r["ms"] for r in successful]
    ttft = [r["ttft_ms"] for r in successful if "ttft_ms" in r]
    timely = [r for r in successful if r["ms"] <= r["deadline_ms"]]
    useful = sum(r["correct"] for r in timely)
    cold = [r["ms"] for record in records for r in record["cold"]]
    deletion = [ms for record in records for ms in record["delete_ms"]]
    status = Counter(r["status"] for r in rows)
    refused = status[429] + status[503]
    return dict(
        offered=len(rows),
        completed=len(successful),
        correct=sum(r["correct"] for r in rows),
        http429=status[429],
        http503=status[503],
        http504=status[504],
        rejected_pct=100 * refused / len(rows),
        on_time=len(timely),
        on_time_pct=100 * len(timely) / len(rows),
        correct_on_time=useful,
        correct_on_time_pct=100 * useful / len(rows),
        seconds=elapsed,
        goodput=useful / elapsed,
        including_setup_per_s=useful / (elapsed + sum(cold) / 1000),
        p50_ms=median(latency) if latency else None,
        p95_ms=percentile(latency, 0.95),
        ttft_p50_ms=median(ttft) if ttft else None,
        ttft_p95_ms=percentile(ttft, 0.95),
        registrations=len(cold),
        register_seconds=sum(cold) / 1000,
        register_p50_ms=median(cold) if cold else None,
        delete_p50_ms=median(deletion) if deletion else None,
    )


def paired(pairs):
    both = []
    for direct, gateway in pairs:
        for a, b in zip(direct["rows"], gateway["rows"], strict=True):
            check(a["request"] == b["request"], "Unmatched payload")
            if a["done"] and b["done"]:
                both.append((a, b))
    delta = [b["ms"] - a["ms"] for a, b in both]
    token = [b["ttft_ms"] - a["ttft_ms"] for a, b in both if "ttft_ms" in a]
    changes = [
        max(abs(x - y) for x, y in zip(a["probabilities"], b["probabilities"], strict=True))
        for a, b in both
        if "probabilities" in a
    ]
    return dict(
        pairs=len(both),
        choice_changes=sum(a["choice"] != b["choice"] for a, b in both),
        text_changes=sum(a.get("output") != b.get("output") for a, b in both) if token else None,
        changed_vectors=sum(v != 0 for v in changes) if changes else None,
        max_abs_difference=max(changes, default=None),
        delta_p50_ms=median(delta) if delta else None,
        delta_p95_ms=percentile(delta, 0.95),
        ttft_delta_p50_ms=median(token) if token else None,
    )


def write(path, rows):
    with path.open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()})


def reduce(source, dest):
    samples = cases()
    summary = []
    comparisons = []
    repeats = []
    classes = []
    runs = []
    for engine in PORTS:
        records = [
            json.loads(line) for line in (source / f"{engine}.jsonl").read_text().splitlines()
        ]
        check([r["warmup"] for r in records[:2]] == list(ORDERS[0]), "Missing warmup")
        expected = [
            (engine, width, repeat, route)
            for width in WIDTHS
            for repeat, order in enumerate(ORDERS)
            for route in order
        ]
        groups = {}
        for key, r in zip(expected, records[2:], strict=True):
            check(
                key == (r["engine"], r["width"], r["repeat"], r["route"]), "Unexpected trial order"
            )
            verify(r, samples)
            groups.setdefault((r["width"], r["route"]), []).append(r)
            runs.append(
                dict(
                    engine=engine,
                    width=r["width"],
                    route=r["route"],
                    repeat=r["repeat"],
                    **summarize([r]),
                )
            )
        for width in WIDTHS:
            for route in ORDERS[0]:
                context = dict(engine=engine, width=width, route=route)
                passes = groups[width, route]
                summary.append(dict(**context, **summarize(passes)))
                first, second = passes
                repeats.append(dict(**context, **paired([(first, second)])))
                for deadline in sorted({sample["deadline"] for sample in samples}):
                    cohort = [
                        dict(
                            record, rows=[r for r in record["rows"] if r["deadline_ms"] == deadline]
                        )
                        for record in passes
                    ]
                    totals = summarize(cohort)
                    fields = (
                        "offered",
                        "completed",
                        "http429",
                        "http503",
                        "http504",
                        "correct",
                        "on_time",
                        "correct_on_time",
                        "correct_on_time_pct",
                        "goodput",
                    )
                    classes.append(
                        dict(**context, deadline_ms=deadline, **{k: totals[k] for k in fields})
                    )
            matched = zip(groups[width, "direct"], groups[width, "gateway"], strict=True)
            comparisons.append(dict(engine=engine, width=width, **paired(matched)))
    dest.mkdir(parents=True, exist_ok=True)
    write(dest / "runs.csv", runs)
    write(dest / "summary.csv", summary)
    write(dest / "pairs.csv", comparisons)
    write(dest / "repeatability.csv", repeats)
    write(dest / "classes.csv", classes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    reduce(args.source, args.dest)
