"""Validate paired Phase 7 archives and export portable evidence tables."""

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path
from statistics import mean, median

from decision_cases import CONFIG, control, corpus, dimensions, fingerprint
from decision_trial import validate


def load(path):
    return json.loads(path.read_text())


def quantile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    pos = fraction * (len(values) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return values[lo] * (hi - pos) + values[hi] * (pos - lo) if hi != lo else values[lo]


def scores(pairs):
    if not pairs:
        return dict(decisions=0, accuracy=None, confidence=None, brier=None, ece=None)
    hits, top, squared = [], [], []
    bins = [[] for _ in range(10)]
    for a, gold in pairs:
        p = a["probabilities"]
        keys = a["keys"]
        if len(keys) != len(set(keys)) or gold not in keys:
            raise ValueError("Ambiguous candidate list or missing answer key")
        validate(a["choice"], dict(zip(keys, p, strict=True)), keys)
        chosen = keys.index(a["choice"])
        confidence = p[chosen]
        correct = int(keys[chosen] == gold)
        hits.append(correct)
        top.append(confidence)
        squared.append(sum((v - int(k == gold)) ** 2 for k, v in zip(keys, p, strict=True)))
        bins[min(9, int(10 * confidence))].append(correct - confidence)
    return dict(
        decisions=len(pairs),
        accuracy=mean(hits),
        confidence=mean(top),
        brier=mean(squared),
        ece=sum(abs(sum(b)) for b in bins) / len(pairs),
    )


def write_table(out, name, rows):
    with (out / (name + ".csv")).open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def reduce_arm(root, arm, tables):
    folder = root / arm
    receipts = {}

    def check(row, name, decisions):
        if row["id"] != name or name in receipts:
            raise ValueError(f"Unexpected or duplicate record {name}")
        if row["latency_ms"] <= 0 or not math.isfinite(row["latency_ms"]):
            raise ValueError("Invalid latency")
        if len(row["gold"]) != decisions or len(row["digest"]) != 64:
            raise ValueError("Invalid case identity")
        receipts[name] = (row["digest"], tuple(row["gold"]))
        if row.get("error"):
            tables["errors"].append(dict(arm=arm, id=name, error=row["error"]))
            return []
        return list(zip(row["answers"], row["gold"], strict=True))

    for clients in CONFIG["clients"]:
        repeats = load(folder / f"anchor-{clients}.json")
        if len(repeats) != 3:
            raise ValueError("Missing anchor repeats")
        for i, wave in enumerate(repeats):
            if len(wave["rows"]) != clients or wave["seconds"] <= 0:
                raise ValueError("Incomplete anchor")
            latencies, pairs = [], []
            for lane, row in enumerate(wave["rows"]):
                answers = check(row, f"anchor-{clients}-{i}-{lane}", 4)
                if answers:
                    latencies.append(row["latency_ms"])
                    pairs.extend(answers)
            tables["anchors"].append(
                dict(
                    arm=arm,
                    clients=clients,
                    repeat=i,
                    offered=clients,
                    completed=len(latencies),
                    p50_ms=quantile(latencies, 0.5),
                    p95_ms=quantile(latencies, 0.95),
                    decisions_s=len(pairs) / wave["seconds"],
                    **scores(pairs),
                )
            )
    expected = dimensions()
    if len(list(folder.glob("grid-*.json"))) != len(expected):
        raise ValueError(f"Incomplete grid for {arm}")
    for shape in expected:
        size, nq, k, clients = shape
        name = "-".join(map(str, shape))
        obs = load(folder / f"grid-{name}.json")
        if list(shape) != obs["shape"] or len(obs["rows"]) != clients or obs["seconds"] <= 0:
            raise ValueError("Unexpected load group")
        pairs, latency, tokens = [], [], []
        for lane, row in enumerate(obs["rows"]):
            answers = check(row, f"{name}-{lane}", nq)
            if answers:
                if any(len(a["keys"]) != k for a, _ in answers):
                    raise ValueError("Wrong candidate cardinality")
                pairs.extend(answers)
                latency.append(row["latency_ms"])
                tokens.append(row["input_tokens"])
        tables["grid"].append(
            dict(
                arm=arm,
                state_tokens=size,
                questions=nq,
                candidates=k,
                clients=clients,
                offered=clients,
                completed=len(latency),
                seconds=obs["seconds"],
                decisions_s=len(pairs) / obs["seconds"],
                p50_ms=quantile(latency, 0.5),
                p95_ms=quantile(latency, 0.95),
                mean_input_tokens=mean(tokens) if tokens else None,
                **scores(pairs),
            )
        )
    for n in (1, 2):
        obs = load(folder / f"control-{n}.json")
        if len(obs) != CONFIG["control_repeats"]:
            raise ValueError("Incomplete controls")
        latency = []
        for i, w in enumerate(obs):
            (row,) = w["rows"]
            check(row, f"control-{n}-{i}", n)
            p, gold = control(n)
            if (row["digest"], row["gold"]) != (fingerprint(p), gold):
                raise ValueError("Incorrect meeting control")
            if "error" not in row:
                latency.append(row["latency_ms"])
        tables["controls"].append(
            dict(
                arm=arm,
                questions=n,
                offered=len(obs),
                completed=len(latency),
                median_ms=median(latency) if latency else None,
                p95_ms=quantile(latency, 0.95),
            )
        )
    families = {}
    all_pairs = []
    for w, (name, p, gold) in zip(load(folder / "quality.json"), corpus(), strict=True):
        (row,) = w["rows"]
        pairs = check(row, name, 1)
        if (row["digest"], row["gold"]) != (fingerprint(p), gold):
            raise ValueError("Incorrect labeled case")
        family = name.split("-")[0]
        families.setdefault(family, []).extend(pairs)
        all_pairs.extend(pairs)
        tables["labels"].append(
            dict(
                arm=arm,
                id=name,
                gold=gold[0],
                choice=pairs[0][0]["choice"] if pairs else "",
                keys=json.dumps(list(p["questions"]["action"]["criteria"])),
                probabilities=json.dumps(pairs[0][0]["probabilities"] if pairs else []),
            )
        )
    for family, pairs in [*families.items(), ("all", all_pairs)]:
        tables["quality"].append(
            dict(arm=arm, family=family, offered=60 if family == "all" else 12, **scores(pairs))
        )
    return receipts


def profile_rows(root):
    data = load(root / "profile.json")
    expected = {
        (size, n, reuse)
        for size in CONFIG["state_tokens"]
        for n in CONFIG["questions"]
        for reuse in ([True] if n == 1 else [False, True])
    }
    rows = []
    observed = set()
    for p in data["records"]:
        key = (p["size"], p["questions"], p["reuse"])
        if key in observed:
            raise ValueError("Duplicate profile")
        observed.add(key)
        stages = Counter()
        for ev in p["events"]:
            stages[ev["stage"]] += ev["ms"]
        rows.append(
            dict(
                state_tokens=key[0],
                questions=key[1],
                reuse=key[2],
                error=p.get("error", ""),
                total_ms=p["ms"],
                **{
                    s + "_ms": stages[s]
                    for s in ("render", "state", "questions", "fused", "readout")
                },
                question_batches=sum(e["stage"] == "questions" for e in p["events"]),
                kv_bytes=max((e.get("state_bytes", 0) for e in p["events"]), default=0),
                row_bytes=sum(e.get("bytes", 0) for e in p["events"]),
                base_bytes=p["base_bytes"],
                peak_bytes=p["peak_bytes"],
            )
        )
    if observed != expected:
        raise ValueError("Missing profiles")
    return rows


def reuse_pairs(root):
    raw = load(root / "profile.json")["records"]
    by_key = {(r["size"], r["questions"], r["reuse"]): r for r in raw}
    matched = []
    for (size, n, reuse), cached in sorted(by_key.items()):
        if not reuse or n == 1:
            continue
        full = by_key[size, n, False]
        common = dict(state_tokens=size, questions=n)
        if cached.get("error") or full.get("error"):
            matched.append(
                dict(**common, compared=0, same_choices=0, max_probability_delta=None, speedup=None)
            )
            continue
        lhs, rhs = cached["answers"], full["answers"]
        if set(lhs) != set(rhs) or len(lhs) != n:
            raise ValueError("Incomplete profile answer set")
        deltas = []
        for name, a in lhs.items():
            b = rhs[name]
            if set(a["probabilities"]) != set(b["probabilities"]):
                raise ValueError("Reference candidate keys differ")
            deltas.extend(abs(p - b["probabilities"][key]) for key, p in a["probabilities"].items())
        matched.append(
            dict(
                **common,
                compared=n,
                same_choices=sum(a["choice"] == rhs[k]["choice"] for k, a in lhs.items()),
                max_probability_delta=max(deltas),
                speedup=full["ms"] / cached["ms"],
            )
        )
    return matched


def device_samples(root, arm):
    with (root / (arm + "-gpu.csv")).open() as src:
        samples = list(csv.reader(src))
    memory = [int(r[1].strip()) for r in samples[1:] if len(r) == 3]
    if not memory:
        raise ValueError("Missing device samples")
    return dict(
        arm=arm, samples=len(memory), peak_used_mib=max(memory), p50_used_mib=median(memory)
    )


def report(decider, qwen, out):
    tables = {k: [] for k in ("grid", "quality", "labels", "controls", "anchors", "errors")}
    left = reduce_arm(decider, "decider", tables)
    right = reduce_arm(qwen, "qwen", tables)
    if left != right:
        raise ValueError("Engines did not receive the same cases")
    tables["profile"] = profile_rows(decider)
    tables["reuse"] = reuse_pairs(decider)
    tables["memory"] = [device_samples(decider, "decider"), device_samples(qwen, "qwen")]
    out.mkdir(parents=True, exist_ok=True)
    for key, rows in tables.items():
        if rows:
            write_table(out, key, rows)
    return tables


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("decider", "qwen", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    report(args.decider, args.qwen, args.out)
