"""Validate complete matched Phase 8.5 archives and summarize offered decisions."""

import argparse
import hashlib
import json
import math
from collections import defaultdict
from itertools import accumulate
from pathlib import Path
from statistics import mean

from context_trial import ANCHORS, FIXTURE, SETTINGS, treatments
from decision_cases import agent_cases
from decision_report import quantile, scores, write_table
from decision_trial import validate


def load(path):
    return json.loads(path.read_text())


def summarize(rows, seconds):
    if not math.isfinite(seconds) or seconds <= 0 or not rows:
        raise ValueError("Invalid elapsed time or empty offered workload")
    answers = [(r["answer"], r["gold"]) for r in rows if "answer" in r]
    correct = sum(a["choice"] == g for a, g in answers)
    on_time = sum(
        r.get("answer", {}).get("choice") == r["gold"] and r["latency_ms"] <= r["slo_ms"]
        for r in rows
    )
    return dict(
        unique_cases=len({r["id"] for r in rows}),
        offered=len(rows),
        completed=len(answers),
        coverage=len(answers) / len(rows),
        errors=len(rows) - len(answers),
        correct=correct,
        correct_on_time=on_time,
        seconds=seconds,
        goodput=on_time / seconds,
        attainment=on_time / len(rows),
        p50_ms=quantile([r["latency_ms"] for r in rows], 0.5),
        p95_ms=quantile([r["latency_ms"] for r in rows], 0.95),
        mean_build_ms=mean(r["build_ms"] for r in rows),
        mean_state_tokens=mean(r["raw_state_tokens"] for r in rows),
        evidence_recall=mean(r["evidence_recall"] for r in rows),
        registrations=sum("registration" in r for r in rows),
        **scores(answers),
    )


def records(folder, engine, phase9a=False):
    meta = load(folder / "metadata.json")
    if meta["fixture_sha256"] != hashlib.sha256(FIXTURE.read_bytes()).hexdigest():
        raise ValueError("Fixture version mismatch")
    steps = list(agent_cases())
    expected = {
        (s["split"], i, s["trace"], p, m)
        for s in steps
        for i in range(1 if s["split"] == "dev" else SETTINGS["repeats"])
        for p, m in treatments(engine, phase9a)
    }
    groups = []
    for path in sorted([*folder.glob("heldout-*.json"), *folder.glob("dev-*.json")]):
        g = load(path)
        key = tuple(g[k] for k in ("split", "repeat", "trace", "policy", "mode"))
        if key not in expected:
            raise ValueError(f"Duplicate or unexpected session {key}")
        expected.remove(key)
        elapsed = g["seconds"]
        if not math.isfinite(elapsed) or elapsed <= 0:
            raise ValueError("Invalid session duration")
        scheduled = [s for s in steps if s["trace"] == g["trace"]]
        for step, row in zip(scheduled, g["rows"], strict=True):
            if (row["id"], row["gold"], row["slo_ms"]) != (
                step["id"],
                step["gold"],
                step["slo_ms"],
            ):
                raise ValueError("Case identity or target mismatch")
            ms = row["latency_ms"]
            if not 0 < ms <= elapsed * 1000 or ("answer" in row) == ("error" in row):
                raise ValueError("Invalid decision outcome")
            a = row.get("answer")
            if a:
                if engine in ("off", "on"):
                    cached = row["cached_tokens"]
                    if not (0 <= cached <= row["prompt_tokens"]):
                        raise ValueError("Invalid cached token count")
                    if (engine == "off" or step["predecessor"] is None) and cached:
                        raise ValueError("Unexpected warm prefix in a cold session")
                if a["keys"] != list(step["criteria"]):
                    raise ValueError("Changed candidate order")
                validate(
                    a["choice"], dict(zip(a["keys"], a["probabilities"], strict=True)), a["keys"]
                )
            row.update(
                family=step["family"],
                version=step["version"],
                evidence_recall=len(set(step["evidence"]) & set(row["evidence"]))
                / len(step["evidence"]),
            )
        if g["split"] == "heldout":
            groups.append(g)
    if expected:
        raise ValueError(f"Missing {len(expected)} offered sessions")
    return groups


def summarize_sessions(groups, fields):
    buckets = defaultdict(list)
    for g in groups:
        key = tuple(g[k] if k in g else g["rows"][0][k] for k in fields)
        buckets[key].append(g)
    return [
        dict(
            zip(fields, key, strict=True),
            **summarize(
                [r for g in entries for r in g["rows"]], sum(g["seconds"] for g in entries)
            ),
        )
        for key, entries in sorted(buckets.items())
    ]


def max_delta(a, b):
    if not a or not b:
        return None
    return max(abs(x - y) for x, y in zip(a["probabilities"], b["probabilities"], strict=True))


def paired(groups):
    by_mode = {(g["repeat"], r["id"], g["policy"], g["mode"]): r for g in groups for r in g["rows"]}
    base = {
        (g["repeat"], r["id"]): r
        for g in groups
        if (g["policy"], g["mode"]) == ("full", "fresh")
        for r in g["rows"]
    }
    matched, hashes, qwen_prompts = [], {}, {}
    for g in groups:
        for r in g["rows"]:
            k = (g["policy"], r["id"])
            if hashes.setdefault(k, r["digest"]) != r["digest"]:
                raise ValueError("Mismatched or nondeterministic treatment inputs")
            if g["mode"] in ("off", "on") and "answer" in r:
                prompt = (r["prompt_sha256"], r["prompt_tokens"])
                if qwen_prompts.setdefault(k, prompt) != prompt:
                    raise ValueError("Qwen cache mode changed the rendered prompt")
            b = base[g["repeat"], r["id"]]
            a, ref = r.get("answer"), b.get("answer")
            sibling = None
            if g["mode"] in ("registered", "on"):
                reference_mode = "fresh" if g["mode"] == "registered" else "off"
                sibling = by_mode[g["repeat"], r["id"], g["policy"], reference_mode].get("answer")
            delta = max_delta(a, ref) if g["mode"] not in ("off", "on") else None
            margin = None
            if a:
                top = sorted(a["probabilities"], reverse=True)
                margin = top[0] - top[1]
            correct = a is not None and a["choice"] == r["gold"]
            kind = "correct"
            if not a:
                kind = "request_error"
            elif not correct:
                if r["evidence_recall"] < 1:
                    kind = "missing_evidence"
                elif r["version"] == 2:
                    kind = "incorrect_after_correction"
                else:
                    kind = "incorrect_with_evidence"
            matched.append(
                dict(
                    policy=g["policy"],
                    mode=g["mode"],
                    repeat=g["repeat"],
                    id=r["id"],
                    family=r["family"],
                    version=r["version"],
                    gold=r["gold"],
                    choice=a["choice"] if a else "",
                    correct=int(correct),
                    kind=kind,
                    near_tie=margin is not None and margin <= 0.02,
                    margin=margin,
                    full_choice=ref["choice"] if ref else "",
                    max_abs_vs_full=delta,
                    uncached_choice=sibling["choice"] if sibling else "",
                    max_abs_vs_identical_uncached=max_delta(a, sibling),
                    evidence_recall=r["evidence_recall"],
                    ms=r["latency_ms"],
                    slo_ms=r["slo_ms"],
                    raw_state_tokens=r["raw_state_tokens"],
                    registration_ms=r.get("registration", {}).get("client_ms"),
                    instruction_tokens=r["instruction_tokens"],
                    query_ms=r.get("timing", {}).get("question_ms"),
                    readout_ms=r.get("timing", {}).get("readout_ms"),
                    queue_ms=r.get("timing", {}).get("queue_ms"),
                    service_ms=r.get("timing", {}).get("service_ms"),
                    encode_ms=r.get("registration", {}).get("timing", {}).get("encode_ms"),
                    registration_bytes=r.get("registration", {}).get("bytes"),
                    cached_tokens=r.get("cached_tokens"),
                    prompt_tokens=r.get("prompt_tokens"),
                )
            )
    return matched


def controls(off, on, phase7=None):
    result = []
    for size in (1024, 16384):
        for n in (4, 16):
            for lane in range(4):
                name = f"control-{size}-{n}-{lane}.json"
                a, b = load(off / name), load(on / name)
                if a["digest"] != b["digest"] or len(a["rows"]) != n:
                    raise ValueError("Mismatched historical state")
                for i, (x, y) in enumerate(zip(a["rows"], b["rows"], strict=True)):
                    for key in ("id", "digest", "gold", "prompt_sha256", "prompt_tokens"):
                        if x[key] != y[key]:
                            raise ValueError(f"Mismatched historical prompt {key}")
                    if x["cached_tokens"] != 0 or (i == 0 and y["cached_tokens"] != 0):
                        raise ValueError("Unexpected cold prefix hit")
                savings = list(
                    accumulate(
                        x["latency_ms"] - y["latency_ms"]
                        for x, y in zip(a["rows"], b["rows"], strict=True)
                    )
                )
                crossover = next((i + 1 for i in range(n) if min(savings[i:]) > 0), None)
                old = None
                if phase7:
                    source = load(phase7 / f"representation-{size}-{n}-8-4-{lane}.json")
                    if source["joint"]["rows"][0]["digest"] != a["digest"]:
                        raise ValueError("Historical Phase 7 state changed")
                    old = [wave["rows"][0] for wave in source["split"]]
                    for prior, current in zip(old, a["rows"], strict=True):
                        if prior["digest"] != current["digest"] or prior["gold"] != [
                            current["gold"]
                        ]:
                            raise ValueError("Historical Phase 7 single-question input changed")
                for mode, g in (("off", a), ("on", b)):
                    rows = g["rows"]
                    result.append(
                        dict(
                            size=size,
                            questions=n,
                            lane=lane,
                            cache=mode,
                            first_request_ms=rows[0]["latency_ms"],
                            later_request_p50_ms=quantile([r["latency_ms"] for r in rows[1:]], 0.5),
                            first_sustained_cumulative_advantage=(
                                crossover if mode == "on" else None
                            ),
                            offered=n,
                            phase7_correct=(
                                sum(r["answers"][0]["choice"] == r["gold"][0] for r in old)
                                if old
                                else None
                            ),
                            phase7_same_choice=(
                                sum(
                                    r["answer"]["choice"] == h["answers"][0]["choice"]
                                    for r, h in zip(rows, old, strict=True)
                                )
                                if old
                                else None
                            ),
                            correct=sum(r["answer"]["choice"] == r["gold"] for r in rows),
                            seconds=g["seconds"],
                            cached_tokens=sum(r["cached_tokens"] for r in rows),
                            prompt_tokens=sum(r["prompt_tokens"] for r in rows),
                        )
                    )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("decider", type=Path, help="collected out/context-decider directory")
    p.add_argument("output", type=Path)
    p.add_argument("--qwen", type=Path, nargs=2, metavar=("OFF", "ON"))
    p.add_argument(
        "--phase7-control",
        type=Path,
        help="historical Phase 7 representation archive's qwen subdirectory",
    )
    args = p.parse_args()
    groups = records(args.decider, "decider")
    out = args.output
    out.mkdir(exist_ok=True, parents=True)
    anchors = load(args.decider / "anchors.json")
    expected = load(ANCHORS)
    replay = []
    for a, e in zip(anchors, expected, strict=True):
        if any(a[k] != v for k, v in e.items()):
            raise ValueError("Incorrect historical reference")
        actual = a["actual"]
        replay.append(
            dict(
                tokens=a["tokens"],
                digest=a["digest"],
                gold=a["gold"],
                reference=a["choice"],
                actual=actual["choice"],
                ms=a["ms"],
                max_abs=max(
                    abs(p - actual["probabilities"][k]) for k, p in e["probabilities"].items()
                ),
            )
        )
    if args.qwen:
        for folder, mode in zip(args.qwen, ("off", "on"), strict=True):
            groups.extend(records(folder, mode))
        write_table(out, "qwen-controls", controls(*args.qwen, args.phase7_control))
    policies = summarize_sessions(groups, ["policy", "mode"])
    write_table(out, "policies", policies)
    for filename, fields in [
        ("repeats", ["policy", "mode", "repeat"]),
        ("families", ["family", "policy", "mode"]),
    ]:
        write_table(out, filename, summarize_sessions(groups, fields))
    comparisons = paired(groups)
    write_table(out, "paired", comparisons)
    baseline = next(p for p in policies if (p["policy"], p["mode"]) == ("full", "fresh"))
    immutable = next(p for p in policies if (p["policy"], p["mode"]) == ("immutable", "registered"))
    regressions = [
        r
        for r in comparisons
        if (r["policy"], r["mode"]) == ("immutable", "registered")
        and r["version"] == 2
        and r["full_choice"] == r["gold"]
        and not r["correct"]
    ]
    quality_ok = immutable["correct"] >= baseline["correct"] and not regressions
    improves_rate = immutable["goodput"] > baseline["goodput"]
    write_table(
        out,
        "immutable-gate",
        [
            dict(
                additional_correction_errors=len(regressions),
                correct_change=immutable["correct"] - baseline["correct"],
                goodput_change=immutable["goodput"] - baseline["goodput"],
                passes=quality_ok and improves_rate,
            )
        ],
    )
    write_table(out, "anchors", replay)


if __name__ == "__main__":
    main()
