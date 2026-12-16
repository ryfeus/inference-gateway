"""Audit the restored Phase 9C matrix and aggregate offered decision outcomes."""

import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from decision_cases import completion_prompt
from decision_trial import validate
from trace_cases import ARMS, DATA, FIXTURE, TRACES, snapshot
from trace_trial import digest

DIMS = ("engine", "mode", "workload", "profile", "temperature")
IDENTITY = (*DIMS, "repeat")
RATE = 0.9776


def pct(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1] if values else None


def write(path, rows):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def assess(r, q):
    ok = r["status"] == "ok"
    a = r["answer"]
    latency = r["done_ms"] - r["eligible_ms"]
    correct = ok and a["choice"] in [q["gold"], *q["alternatives"]]
    return dict(
        latency_ms=latency,
        correct=int(correct),
        timely=int(ok and latency <= DATA["deadlines_ms"][q["family"]]),
        won=int(correct and latency <= DATA["deadlines_ms"][q["family"]]),
    )


def audit_cell(cell, traces):
    """Independently rebuild each labeled offer and check both clocks and vectors."""
    index = {t["id"]: t for t in traces}
    expected = {
        (t["id"], i, q["family"])
        for t in traces
        for i, s in enumerate(t["stages"])
        for q in s["questions"]
    }
    seen = set()
    rows = []
    pairs = defaultdict(list)
    meta = {k: cell[k] for k in IDENTITY}
    if not math.isfinite(cell["seconds"]) or cell["seconds"] <= 0:
        raise ValueError("Invalid cohort wall time")
    for r in cell["rows"]:
        tr, idx, fam = r["trace"], r["stage"], r["family"]
        key = (tr, idx, fam)
        if key not in expected or key in seen:
            raise ValueError(f"Unexpected offer {key}")
        seen.add(key)
        t = index[tr]
        stage = t["stages"][idx]
        q = next(q for q in stage["questions"] if q["family"] == fam)
        v = snapshot(t, idx, "latest" if cell["mode"] == "latest" else "full")[fam]
        criteria = v["question"]["criteria"]
        if (
            r["payload_sha"],
            r["visible"],
            r["state_sha"],
            r["catalog_sha"],
            r["catalog_revision"],
            r["state_version"],
        ) != (
            v["digest"],
            v["visible"],
            digest(v["state"]),
            digest(json.dumps(list(criteria.items()))),
            stage["catalog_revision"],
            1 if t["layout"] == "immutable" else idx + 1,
        ):
            raise ValueError(f"Visibility or input mismatch at {key}")
        if not {q["gold"], *q["alternatives"]} <= set(criteria) or not set(q["evidence"]) <= set(
            snapshot(t, idx)[fam]["visible"]
        ):
            raise ValueError("Unresolvable label or missing source evidence")
        e, d, end = r["eligible_ms"], r["dispatch_ms"], r["drain_ms"]
        if not (
            0
            <= r["root_ms"]
            <= e
            <= r["done_ms"]
            <= end
            <= r["stage_end_ms"]
            <= cell["seconds"] * 1000
        ) or (d is not None and not e <= d <= end):
            raise ValueError(f"Invalid offer clock at {key}")
        withdraw = q["withdraw_ms"]
        if r["status"] not in ("ok", "cancelled", "error", "rejected"):
            raise ValueError("Unknown disposition")
        cancelled = r["status"] == "cancelled"
        deadline = e + withdraw if withdraw is not None else None
        if cancelled != (deadline is not None and deadline <= end):
            raise ValueError(f"Incorrect withdrawal disposition at {key}")
        if (d is None and not cancelled) or (
            d is not None and deadline is not None and d >= deadline
        ):
            raise ValueError("Invalid dispatch of an offered decision")
        if r["done_ms"] != (deadline if cancelled else end):
            raise ValueError("Incorrect terminal time")
        a = r["answer"]
        if r["status"] == "ok" or (a and not r.get("error")):
            validate(a["choice"], a["probabilities"], list(criteria))
        result = assess(r, q)
        u = r["usage"]
        if a and not r.get("error") and cell["engine"].startswith("qwen"):
            prompt = completion_prompt(dict(state=v["state"], questions={"action": v["question"]}))
            if (
                digest(prompt) != u["prompt_sha256"]
                or not 0 <= u["cached_tokens"] <= u["prompt_tokens"]
            ):
                raise ValueError("Generative prompt or token accounting mismatch")
            if cell["engine"] == "qwen35-off" and u["cached_tokens"] != 0:
                raise ValueError("Prefix hits with cache disabled")
        if a and not r.get("error") and cell["engine"] == "clm":
            if (
                u["action_hits"] + u["action_encodes"] != len(criteria)
                or min(u["action_hits"], u["action_encodes"], u["vector_bytes"]) < 0
            ):
                raise ValueError("CLM candidate cache accounting mismatch")
            if cell["mode"] == "fresh" and (u["action_hits"] or u["vector_bytes"]):
                raise ValueError("Action reuse with cache disabled")
        row = dict(
            **meta,
            trace=tr,
            stage=idx,
            family=fam,
            deadline_ms=DATA["deadlines_ms"][fam],
            root_ms=r["root_ms"],
            eligible_ms=e,
            dispatch_ms=d,
            drain_ms=end,
            stage_end_ms=r["stage_end_ms"],
            status=r["status"],
            withdraw_ms=withdraw,
            **result,
            gold=q["gold"],
            alternatives="|".join(q["alternatives"]),
            observed=q["illustrative_choice"],
            choice=a["choice"] if a else None,
            evidence_kept=len(set(q["evidence"]) & set(r["visible"])),
            evidence_needed=len(q["evidence"]),
            payload_sha=r["payload_sha"],
            state_sha=r["state_sha"],
            catalog_sha=r["catalog_sha"],
            state_version=r["state_version"],
            catalog_revision=r["catalog_revision"],
            probabilities=json.dumps(a["probabilities"], separators=(",", ":")) if a else None,
            prompt_tokens=u.get("prompt_tokens"),
            cached_tokens=u.get("cached_tokens"),
            action_hits=u.get("action_hits"),
            action_encodes=u.get("action_encodes"),
            vector_bytes=u.get("vector_bytes"),
            new_registration=u.get("new_registration"),
            registration_ms=u.get("registration_ms"),
            coalesced=u.get("coalesced"),
            client_queue_ms=u.get("client_queue_ms"),
        )
        rows.append(row)
        pairs[tr, idx].append(row)
    if seen != expected:
        raise ValueError("Missing trace offers")
    for t in traces:
        previous = 0
        for i, s in enumerate(t["stages"]):
            pair = pairs[t["id"], i]
            if any(r["eligible_ms"] != max(r["root_ms"] + s["release_ms"], previous) for r in pair):
                raise ValueError("Broken stage dependency")
            if cell["profile"] == "burst" and pair[0]["root_ms"] != t["root_ms"]:
                raise ValueError("Incorrect root arrival")
            previous = pair[0]["stage_end_ms"]
            if previous != pair[1]["stage_end_ms"]:
                raise ValueError("Siblings did not share a barrier")
    return rows


def summary(rows):
    ok = [r for r in rows if r["status"] == "ok"]
    return dict(
        offered=len(rows),
        unique_cases=len({(r["trace"], r["family"]) for r in rows}),
        completed=len(ok),
        correct=sum(r["correct"] for r in rows),
        timely=sum(r["timely"] for r in rows),
        correct_on_time=sum(r["won"] for r in rows),
        cancelled=sum(r["status"] == "cancelled" for r in rows),
        rejected=sum(r["status"] == "rejected" for r in rows),
        errors=sum(r["status"] == "error" for r in rows),
        attainment=sum(r["won"] for r in rows) / len(rows),
        accuracy=sum(r["correct"] for r in ok) / len(ok) if ok else None,
        p50_ms=pct([r["latency_ms"] for r in ok], 0.5),
        p95_ms=pct([r["latency_ms"] for r in ok], 0.95),
    )


def policy(rows, seconds):
    s = summary(rows)
    return dict(
        **s,
        seconds=seconds,
        goodput=s["correct_on_time"] / seconds,
        compute_usd_per_1k=RATE * seconds / 3.6 / s["correct_on_time"]
        if s["correct_on_time"]
        else None,
    )


def workload_metrics(rows, cache):
    # Count dispatched decisions; siblings in a native joint request share a timestamp.
    sent = sorted(
        (r for r in rows if r["dispatch_ms"] is not None),
        key=lambda r: (r["dispatch_ms"], r["trace"], r["stage"]),
    )
    by_state = Counter(r["state_sha"] for r in sent)
    last = {}
    gaps, intervals = [], []
    for i, r in enumerate(sent):
        st = r["state_sha"]
        if st in last:
            j, when = last[st]
            gaps.append(i - j - 1)
            intervals.append(r["dispatch_ms"] - when)
        last[st] = i, r["dispatch_ms"]
    return dict(
        distinct_states=len(by_state),
        min_calls_per_state=min(by_state.values(), default=0),
        max_calls_per_state=max(by_state.values(), default=0),
        repeated_dispatches=len(gaps),
        median_intervening=pct(gaps, 0.5),
        max_intervening=max(gaps, default=None),
        median_interval_ms=pct(intervals, 0.5),
        p95_interval_ms=pct(intervals, 0.95),
        distinct_catalogs=len({r["catalog_sha"] for r in sent}),
        registrations=sum(r["new_registration"] or 0 for r in rows),
        coalesced=sum(r["coalesced"] or 0 for r in rows),
        registry_bytes=cache.get("bytes"),
        registry_entries=cache.get("entries"),
        max_action_bytes=max((r["vector_bytes"] or 0 for r in sent), default=0),
        action_hits=sum(r["action_hits"] or 0 for r in sent),
        action_encodes=sum(r["action_encodes"] or 0 for r in sent),
        cached_tokens=sum(r["cached_tokens"] or 0 for r in sent),
        prompt_tokens=sum(r["prompt_tokens"] or 0 for r in sent),
    )


def paired(all_rows):
    refs = {tuple(r[k] for k in (*IDENTITY, "trace", "family")): r for r in all_rows}
    diffs = []
    for r in all_rows:
        if r["mode"] in ("registered", "joint", "cached"):
            engine, mode = r["engine"], "fresh"
        elif (r["engine"], r["mode"]) == ("qwen35-on", "full"):
            engine, mode = "qwen35-off", "full"
        else:
            continue
        ref = refs[(engine, mode, *(r[k] for k in (*IDENTITY[2:], "trace", "family")))]
        if ref["payload_sha"] != r["payload_sha"]:
            raise ValueError("Matched arms have different inputs")
        if ref["status"] != "ok" or r["status"] != "ok":
            continue
        p, q = map(json.loads, (r["probabilities"], ref["probabilities"]))
        diffs.append(
            dict(
                **{k: r[k] for k in (*IDENTITY, "trace", "family")},
                changed=int(r["choice"] != ref["choice"]),
                max_probability_delta=max(abs(p[k] - q[k]) for k in q),
            )
        )
    return diffs


def crossover(rows):
    ends = {
        (
            r["mode"],
            r["workload"],
            r["profile"],
            r["temperature"],
            r["repeat"],
            r["trace"],
            r["stage"],
        ): r["stage_end_ms"] - r["root_ms"]
        for r in rows
        if r["engine"] == "decider"
    }
    results = []
    for k in ends:
        mode, *cell, stage = k
        if mode != "registered" or stage != 0:
            continue
        for base in ("fresh", "joint"):
            differences = [ends[(base, *cell, s)] - ends[(mode, *cell, s)] for s in range(3)]
            cross = next((2 * (i + 1) for i in range(3) if min(differences[i:]) > 0), None)
            results.append(
                dict(zip((*DIMS[2:], "repeat", "trace"), cell, strict=True))
                | dict(
                    reference=base,
                    sustained_from_offers=cross,
                    saved_at_2_ms=differences[0],
                    saved_at_4_ms=differences[1],
                    saved_at_6_ms=differences[2],
                )
            )
    return results


def trace_shapes():
    result = []
    for t in TRACES:
        state_sizes, catalogs, edits = {}, set(), set()
        changes = Counter()
        questions = [q for stage in t["stages"] for q in stage["questions"]]
        for i, stage in enumerate(t["stages"]):
            if i:
                changes.update(op for op, _, _ in stage["mutations"])
            for family, v in snapshot(t, i).items():
                criteria = v["question"]["criteria"]
                catalogs.add(digest(json.dumps(list(criteria.items()))))
                for key, value in criteria.items():
                    if value != DATA["catalogs"][family][1][key]:
                        edits.add((family, key))
                state_sizes[digest(v["state"])] = len(v["state"].encode())
        result.append(
            dict(
                trace=t["id"],
                split=t["split"],
                workload=t["workload"],
                layout=t["layout"],
                history_lines=t["history_lines"],
                burst_root_ms=t["root_ms"],
                offered=len(questions),
                initial_appends=len(t["stages"][0]["mutations"]),
                later_appends=changes["append"],
                later_edits=changes["edit"],
                later_prepends=changes["prepend"],
                state_versions=len(state_sizes),
                min_state_bytes=min(state_sizes.values()),
                max_state_bytes=max(state_sizes.values()),
                catalogs=len(catalogs),
                reworded_candidates=len(edits),
                ambiguous=sum(bool(q["alternatives"]) for q in questions),
                illustrative_disagreements=sum(
                    q["illustrative_choice"] not in [q["gold"], *q["alternatives"]]
                    for q in questions
                ),
                withdrawals=sum(q["withdraw_ms"] is not None for q in questions),
            )
        )
    return result


def reduce(root, out):
    out.mkdir(exist_ok=True, parents=True)
    rows, cohorts = [], []
    startup = {}
    for engine, modes in ARMS.items():
        directory = root / engine
        metadata = json.loads((directory / "trace-metadata.json").read_bytes())
        if (
            metadata["engine"] != engine
            or metadata["fixture_sha256"] != hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
        ):
            raise ValueError("Fixture or engine mismatch")
        startup[engine] = (
            int((directory / "trace-startup-ms.txt").read_text()) + metadata["client_init_ms"]
        ) / 1000
        expected = {
            (s, w, p, m, i, t)
            for s in ("dev", "heldout")
            for w in ("handoff", "verification")
            for p in (["serial"] if s == "dev" else ["serial", "burst"])
            for m in modes
            for i in range(1 if s == "dev" else 2)
            for t in ("cold", "warm")
        }
        for line in (directory / "trace.jsonl").read_text().splitlines():
            c = json.loads(line)
            k = tuple(
                c[n] for n in ("split", "workload", "profile", "mode", "repeat", "temperature")
            )
            if k not in expected or c["engine"] != engine:
                raise ValueError("Unexpected or duplicate cohort")
            expected.remove(k)
            traces = [t for t in TRACES if (t["split"], t["workload"]) == k[:2]]
            audited = audit_cell(c, traces)
            if c["split"] == "heldout":
                rows.extend(audited)
                cohorts.append(
                    dict(
                        **{k: c[k] for k in IDENTITY},
                        **policy(audited, c["seconds"]),
                        **workload_metrics(audited, c["cache"]),
                    )
                )
        if expected:
            raise ValueError("Incomplete cohort matrix")
    cells = defaultdict(list)
    families = defaultdict(list)
    elapsed = Counter()
    for r in rows:
        key = tuple(r[k] for k in DIMS)
        cells[key].append(r)
        families[(*key, r["family"])].append(r)
    for c in cohorts:
        elapsed[tuple(c[k] for k in DIMS)] += c["seconds"]
    policies = [dict(zip(DIMS, k, strict=True)) | policy(v, elapsed[k]) for k, v in cells.items()]
    for p in policies:
        # Hypothetical dedicated process per cold cohort; one observed launch per engine.
        p["startup_seconds_per_cold_cohort"] = (
            startup[p["engine"]] if p["temperature"] == "cold" else 0
        )
        p["goodput_including_startup"] = p["correct_on_time"] / (
            p["seconds"] + 2 * p["startup_seconds_per_cold_cohort"]
        )
    operations = [
        dict(zip((*DIMS, "family"), k, strict=True)) | summary(v) for k, v in families.items()
    ]
    for name, data in [
        ("trace-shapes", trace_shapes()),
        ("decisions", rows),
        ("cohorts", cohorts),
        ("policies", policies),
        ("operations", operations),
        ("paired", paired(rows)),
        ("crossover", crossover(rows)),
    ]:
        write(out / (name + ".csv"), data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    reduce(args.root, args.out)
