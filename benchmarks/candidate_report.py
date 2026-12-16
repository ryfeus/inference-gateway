"""Validate Phase 9B pair identity, account for cache population and reduce receipts."""

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

from candidate_trial import FIXTURE, MODES, POLICIES, catalog_sequence
from decision_cases import agent_cases, fingerprint
from decision_context import build
from decision_report import quantile, scores, write_table
from decision_trial import validate

HISTORICAL = Path("results/2026-12-11-l4-generative-decisions")


def read_lines(path):
    with path.open() as source:
        yield from (json.loads(line) for line in source)


def check_row(row, payload, gold, encodes, stored, dim):
    criteria = payload["questions"]["action"]["criteria"]
    a = row["answer"]
    probs = a["probabilities"]
    if (row["digest"], row["gold"], list(probs)) != (fingerprint(payload), gold, list(criteria)):
        raise ValueError("Changed input, label or candidate order")
    validate(a["choice"], probs, list(criteria))
    if (row["action_encodes"], row["action_hits"], row["vector_bytes"]) != (
        encodes,
        len(criteria) - encodes,
        stored * dim * 4,
    ):
        raise ValueError("Unexpected action cache population or hits")
    for key in ("latency_ms", "state_ms", "action_encode_ms", "action_lookup_ms", "other_ms"):
        if not math.isfinite(row[key]) or row[key] < 0:
            raise ValueError(f"Invalid {key}")
    if (
        row["state_ms"] <= 0
        or row["input_tokens"] <= 0
        or (row["action_encode_ms"] > 0) != bool(encodes)
    ):
        raise ValueError("Inconsistent encoder work")


def agent_data(raw, dim):
    steps = list(agent_cases())
    traces = defaultdict(list)
    for s in steps:
        traces[s["trace"]].append(s)
    repeats = json.loads(FIXTURE.read_bytes())["repeats"]
    expected = {
        (t, p, m, i)
        for t, pair in traces.items()
        for p in POLICIES
        for m in MODES
        for i in range(repeats if pair[0]["split"] == "heldout" else 1)
    }
    with (HISTORICAL / "decisions.csv").open() as src:
        reference = {
            (r["id"], r["policy"]): r
            for r in csv.DictReader(src)
            if r["model"] == "qwen3" and r["mode"] == "on" and r["repeat"] == "0"
        }
    offers, sessions = [], []
    for g in read_lines(raw / "agents.jsonl"):
        t, p, m, i = (g[k] for k in ("trace", "policy", "mode", "repeat"))
        if (t, p, m, i) not in expected:
            raise ValueError("Unexpected or duplicate agent session")
        expected.remove((t, p, m, i))
        seconds = g["seconds"]
        if (
            not math.isfinite(seconds)
            or seconds <= 0
            or sum(r["latency_ms"] for r in g["rows"]) > seconds * 1000
        ):
            raise ValueError("Invalid session elapsed time")
        for j, (s, r) in enumerate(zip(traces[t], g["rows"], strict=True)):
            if (s["split"], s["id"], s["slo_ms"]) != (g["split"], r["id"], r["slo_ms"]):
                raise ValueError("Invalid offered decision identity")
            payload, _ = build(s, p, None, {})
            width = len(s["criteria"])
            check_row(
                r,
                payload,
                s["gold"],
                width if m == "fresh" or j == 0 else 0,
                width if m == "cached" else 0,
                dim,
            )
            if s["split"] == "heldout":
                old = reference[s["id"], p]
                if (r["digest"], r["gold"], r["slo_ms"]) != (
                    old["payload_sha256"],
                    old["gold"],
                    int(old["slo_ms"]),
                ):
                    raise ValueError("Phase 9A pair mismatch")
                offers.append(
                    dict(
                        policy=p,
                        mode=m,
                        repeat=i,
                        trace=t,
                        family=s["family"],
                        version=s["version"],
                        **r,
                    )
                )
        if g["split"] == "heldout":
            sessions.append(
                dict(policy=p, mode=m, repeat=i, family=traces[t][0]["family"], seconds=seconds)
            )
    if expected:
        raise ValueError("Missing agent sessions")
    return offers, sessions


def catalog_data(raw, dim):
    expected = {}
    for repeat in range(3):
        for noise in (0, 2048):
            for n in (2, 8, 32, 64):
                for batch in (1, 32) if (noise, n) == (0, 64) else (32,):
                    for m in MODES:
                        for stage, payload, gold in catalog_sequence(n, noise, repeat):
                            expected[repeat, noise, n, batch, m, stage] = payload, gold
    rows = []
    for r in read_lines(raw / "catalogs.jsonl"):
        key = tuple(r[k] for k in ("repeat", "noise", "count", "batch", "mode", "stage"))
        if key not in expected:
            raise ValueError("Duplicate or unknown catalog request")
        payload, gold = expected.pop(key)
        n = r["count"]
        if r["mode"] == "cached":
            encodes = {"cold": n, "repeat": 0, "reorder": 0, "edit": 1, "novel": n}[r["stage"]]
            stored = {"cold": n, "repeat": n, "reorder": n, "edit": n + 1, "novel": 2 * n + 1}[
                r["stage"]
            ]
        else:
            encodes, stored = n, 0
        check_row(r, payload, gold, encodes, stored, dim)
        rows.append(r)
    if expected:
        raise ValueError("Missing catalog request")
    return rows


def paired(rows, keys):
    refs = {tuple(r[k] for k in keys): r["answer"] for r in rows if r["mode"] == "fresh"}
    result = []
    for r in rows:
        a = r["answer"]
        ref = refs[tuple(r[k] for k in keys)]
        result.append(
            dict(
                **{k: v for k, v in r.items() if k != "answer"},
                choice=a["choice"],
                correct=int(a["choice"] == r["gold"]),
                fresh_choice=ref["choice"],
                max_abs_probability_delta=max(
                    abs(p - ref["probabilities"][k]) for k, p in a["probabilities"].items()
                ),
                probabilities=json.dumps(a["probabilities"], separators=(",", ":")),
            )
        )
    return result


def groups(rows, fields):
    buckets = defaultdict(list)
    for r in rows:
        buckets[tuple(r[k] for k in fields)].append(r)
    return buckets


def summarize_agents(offers, sessions, fields):
    elapsed = groups(sessions, fields)
    out = []
    for k, rows in sorted(groups(offers, fields).items()):
        seconds = sum(s["seconds"] for s in elapsed[k])
        hits = sum(
            r["answer"]["choice"] == r["gold"] and r["latency_ms"] <= r["slo_ms"] for r in rows
        )
        answers = []
        for r in rows:
            a = r["answer"]
            answers.append(
                (
                    dict(
                        choice=a["choice"],
                        keys=list(a["probabilities"]),
                        probabilities=list(a["probabilities"].values()),
                    ),
                    r["gold"],
                )
            )
        out.append(
            dict(
                zip(fields, k, strict=True),
                offered=len(rows),
                completed=len(rows),
                unique_cases=len({r["id"] for r in rows}),
                correct=sum(a["choice"] == y for a, y in answers),
                correct_on_time=hits,
                seconds=seconds,
                goodput=hits / seconds,
                attainment=hits / len(rows),
                p95_ms=quantile([r["latency_ms"] for r in rows], 0.95),
                first_p50_ms=median(r["latency_ms"] for r in rows if r["version"] == 1),
                later_p50_ms=median(r["latency_ms"] for r in rows if r["version"] == 2),
                mean_action_ms=mean(r["action_encode_ms"] for r in rows),
                mean_state_ms=mean(r["state_ms"] for r in rows),
                **scores(answers),
            )
        )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    dim = json.loads((args.raw / "metadata.json").read_bytes())["head_dim"]
    offers, sessions = agent_data(args.raw, dim)
    controls = catalog_data(args.raw, dim)
    for name, fields in (
        ("policies", ["policy", "mode"]),
        ("repeats", ["policy", "mode", "repeat"]),
        ("families", ["policy", "mode", "family"]),
    ):
        write_table(args.output, name, summarize_agents(offers, sessions, fields))
    write_table(args.output, "decisions", paired(offers, ["id", "repeat", "policy"]))
    controls = paired(controls, ["repeat", "noise", "count", "batch", "stage"])
    write_table(args.output, "catalog-requests", controls)
    fields = ["count", "noise", "batch", "mode", "stage"]
    summary = []
    for key, rows in sorted(groups(controls, fields).items()):
        summary.append(
            dict(
                zip(fields, key, strict=True),
                offered=len(rows),
                correct=sum(r["correct"] for r in rows),
                choice_changes=sum(r["choice"] != r["fresh_choice"] for r in rows),
                max_probability_delta=max(r["max_abs_probability_delta"] for r in rows),
                **{
                    k: median(r[k] for r in rows)
                    for k in (
                        "latency_ms",
                        "state_ms",
                        "action_encode_ms",
                        "action_lookup_ms",
                        "other_ms",
                        "action_encodes",
                        "action_hits",
                        "input_tokens",
                        "vector_bytes",
                    )
                },
            )
        )
    write_table(args.output, "catalogs", summary)


if __name__ == "__main__":
    main()
