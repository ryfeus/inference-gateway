"""Audit the isolated Phase 19 trial and reduce paired observations offline."""

import argparse
import math
import tarfile
from collections import defaultdict
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path

from failover_cases import LENGTHS, POLICIES, SEEDS, cases
from fleet_calibration import sha
from fleet_report import write
from pressure_report import delta
from replication_report import ROLES, TOKENIZER, reconcile
from report import percentile
from residency_report import check_steps
from route_cases import require
from route_report import read, verify_cell
from route_trial import Client
from split_report import manifest


def matrix():
    for i in range(len(SEEDS)):
        for arm in LENGTHS:
            tag = f"{arm}-{i}"
            groups = list(cases(tag))
            if arm == "long":
                groups.extend(cases(tag, True))
            yield tag, groups


def restore(runs):
    required = dict(matrix())
    found = {}
    identity = {}
    for run in runs:
        source = run / "source.tar.gz"
        with tarfile.open(source) as archive:
            for path in (
                "benchmarks/failover_cases.py",
                "benchmarks/failover_trial.py",
                "benchmarks/route_trial.py",
                "benchmarks/pressure_cases.py",
                "experiments/overload.json",
                "plans/phase19-failover.md",
            ):
                require(
                    archive.extractfile(path).read() == Path(path).read_bytes(), "Source mismatch"
                )
        pair = [run / role / "out" for role in ROLES]
        for host in pair:
            manifest(host)
            require(
                (host / "source-sha256.txt").read_text().strip() == sha(source),
                "Wrong worker source",
            )
            require(
                (host / "models.env").read_bytes() == Path("serving/models.env").read_bytes(),
                "Wrong build",
            )
            for name in ("gpu.txt", "version.txt", "model.sha256"):
                content = (host / name).read_text()
                require(identity.setdefault(name, content) == content, "Inconsistent workers")
            require(
                "NVIDIA L4" in identity["gpu.txt"]
                and identity["version.txt"].split()[0] == "0.35.0"
                and identity["model.sha256"].split()[0] == TOKENIZER,
                "Wrong model or hardware",
            )
        failed = any((p / "exit-code.txt").read_text().strip() != "0" for p in pair)
        for tag in sorted({d.name for p in pair for d in p.iterdir() if d.is_dir()}):
            require(tag in required and tag not in found, "Unknown or duplicate cell")
            dirs = [p / tag for p in pair]
            files = {f.name for f in dirs[0].glob("*.json.gz")}
            expected = {f"{c.name}.json.gz" for c in required[tag]}
            if files != expected or not all((p / "engine.log").exists() for p in dirs):
                require(failed and files <= expected, "Incomplete cell")
                continue
            if tag.startswith("long-"):
                require(
                    (dirs[0] / "stopped.txt").read_text().strip() == "exited",
                    "Missing stop evidence",
                )
            found[tag] = dirs
    require(found.keys() == required.keys(), "Incomplete paired experiment")
    return found


def attempts(case, o, row):
    """Distinguish trusted admission refusals from submitted but abandoned work."""
    require(all(row[k] == v for k, v in asdict(o).items()), "Changed or repeated offer")
    log = row["attempts"]
    require(1 <= len(log) <= 2 and log[0]["lane"] == o.lane, "Bad first attempt")
    fault = case.fault if o.safe else "healthy"
    refusal = {"saturation": 429, "429": 429, "503": 503, "terminated": 502}.get(fault)
    retry = refusal is not None and case.policy != "reject"
    require(len(log) == 1 + retry, "Missing or unauthorized retry")
    prev = o.at
    calls = 0
    for i, a in enumerate(log):
        require(
            prev <= a["start"] <= a["end"] <= row["finish"]
            and math.isfinite(row["finish"])
            and a["start"] < o.deadlines[1],
            "Attempt clock",
        )
        if i:
            lane = 0 if case.policy == "wait" else 1
            require(
                o.safe and log[0]["proof"] == fault and a["lane"] == lane, "Invalid destination"
            )
            if lane == 0:
                minimum = prev + case.jitter + (0 if case.dead else 1000)
                require(a["start"] >= minimum, "Retry ignored backoff")
        prev = a["end"]
        if refusal and (i == 0 or case.dead and a["lane"] == 0):
            require(
                a["proof"] == fault
                and a["status"] == refusal
                and a["submitted"] is None
                and a["committed"] is None
                and a["closed"] is None
                and not a["complete"]
                and not a["events"]
                and not a["usage"]
                and a["guidance"] == ("" if case.dead else "1"),
                "Unproven refusal",
            )
            if fault == "saturation":
                require(a["depth"] == case.depth, "Queue did not saturate")
            continue
        require(not a["proof"], "Unexpected proof")
        if a["submitted"] is None:
            require(
                a["status"] == 504
                and a["committed"] is None
                and not a["events"]
                and row["finish"] >= o.deadlines[1] - 1,
                "Missing service",
            )
            continue
        calls += 1
        require(a["start"] <= a["submitted"] <= a["closed"] <= a["end"], "Invalid service time")
        if fault == "slow":
            require(
                a["committed"] is None
                and a["status"] == 504
                and row["finish"] >= o.deadlines[1] - 1,
                "Incorrect slow response",
            )
        if a["status"] == 200:
            require(
                a["complete"] and a["submitted"] <= a["committed"] <= a["closed"],
                "Incomplete success",
            )
    require(calls <= 1 and row["status"] == log[-1]["status"], "Duplicate work or wrong result")
    return log[-1]


def score(case, o, row, lab):
    a = attempts(case, o, row)
    _, label, digest = lab.prompt(o.prefix, o.key, 100 + o.seq)
    require(label == row["label"] and digest == row["sha"], "Mismatched input")
    committed = a["committed"] is not None
    ok = a["complete"]
    delivered = ok and row["status"] == 200
    times = [ms for ms, _ in a["events"]]
    require(
        times == sorted(times)
        and all(a["submitted"] <= ms <= a["closed"] for ms in times)
        and all(len(ids) == 1 for _, ids in a["events"]),
        "Stream timing",
    )
    prompt = hit = output = 0
    correct = False
    if ok:
        u = a["usage"]
        prompt = u["prompt_tokens"]
        output = u["completion_tokens"]
        hit = u["prompt_tokens_details"]["cached_tokens"]
        require(
            prompt == o.prefix + 32
            and len(times) == output == o.outputs
            and 0 <= hit <= o.prefix
            and hit % 64 == 0,
            "Token accounting",
        )
        correct = delivered and lab.tokenizer.decode(a["events"][0][1]).strip() == label
    first, finish = o.deadlines
    ttft = times[0] - o.at if committed and times else None
    won = correct and times[0] <= first and row["finish"] <= finish
    sent = a["submitted"] is not None
    return dict(
        role=o.role,
        kind=o.kind,
        seq=o.seq,
        at=o.at,
        status=row["status"],
        lane=a["lane"],
        attempts=len(row["attempts"]),
        submitted=a["submitted"],
        closed=a["closed"],
        wait=a["submitted"] - o.at if sent else None,
        route_ms=a["start"] - o.at,
        remaining_ms=first - a["submitted"] if sent else None,
        service_ms=a["closed"] - a["submitted"] if sent else 0,
        finish=row["finish"],
        ok=int(ok),
        delivered=int(delivered),
        correct=int(correct),
        won=int(won),
        abandoned=int(sent and not delivered),
        prompt=prompt,
        hit=hit,
        output=output,
        ttft=ttft,
        gaps=[b - a for a, b in pairwise(times)] if committed else [],
    )


def summary(group, seconds):
    first = [r["ttft"] for r in group if r["ttft"] is not None]
    gaps = [gap for r in group for gap in r["gaps"]]
    wins = sum(r["won"] for r in group)
    return dict(
        offers=len(group),
        attempts=sum(r["attempts"] for r in group),
        submitted=sum(r["submitted"] is not None for r in group),
        delivered=sum(r["delivered"] for r in group),
        correct=sum(r["correct"] for r in group),
        abandoned=sum(r["abandoned"] for r in group),
        wins=wins,
        fraction=wins / len(group),
        rate=wins / seconds,
        seconds=seconds,
        ttft50_ms=percentile(first, 0.5),
        ttft95_ms=percentile(first, 0.95),
        gap50_ms=percentile(gaps, 0.5),
        gap95_ms=percentile(gaps, 0.95),
        latency95_ms=percentile([r["finish"] - r["at"] for r in group if r["delivered"]], 0.95),
        hits=sum(r["hit"] for r in group),
        computed=sum(r["prompt"] - r["hit"] for r in group),
        generated=sum(r["output"] for r in group),
        service_s=sum(r["service_ms"] for r in group) / 1000,
    )


def lane_work(case, lab, h, g, items, requests):
    a, b = g["before"][h], g["after"][h]
    primed = g["primed"][h]
    keys = case.prime(h)
    for (key, n), r in zip(keys, primed, strict=True):
        _, label, digest = lab.prompt(n, key, 0)
        require(
            r["sha"] == digest
            and r["lane"] == h
            and r["label"] == label
            and r["hit"] == 0
            and r["usage"]["prompt_tokens"] == n + 32
            and r["usage"]["completion_tokens"] == 1
            and r["usage"]["prompt_tokens_details"]["cached_tokens"] == 0,
            "Prime drift",
        )
        requests.append((n + 32, 1))
    jobs = sorted(
        [r for r in items if r["lane"] == h and r["submitted"] is not None],
        key=lambda r: r["submitted"],
    )
    if h == 0 and case.dead:
        require(not jobs and not a and not b and not primed, "Stopped primary received traffic")
        return None
    require(all(x["closed"] <= y["submitted"] for x, y in pairwise(jobs)), "Overlapping FIFO")
    usage = reconcile(a, b, jobs)
    require(not usage["preemptions"] and all(r["ok"] for r in jobs), "Unreconciled GPU work")
    requests.extend((r["prompt"] - r["hit"], r["output"]) for r in jobs)
    # All suffixes including decode fit in one 64-token tail block.
    occupied = sum(n for _, n in keys) + usage["computed"] - 32 * len(jobs)
    evictions = max(0, occupied - 16384) // 64
    require(
        delta(a, b, "kv_block_lifetime_seconds_count") == len(jobs) + evictions,
        "Unexpected block turnover",
    )
    last = max(r["closed"] for r in jobs)
    initial = [r for r in jobs if r["at"] <= 50]
    return dict(
        lane=h,
        **usage,
        evictions=evictions,
        primed_tokens=sum(n + 32 for _, n in keys),
        prime_ms=sum(r["service"] for r in primed),
        last_service_ms=last,
        drain_ms=last - max(r["at"] for r in jobs),
        burst_clear_ms=max((r["closed"] - 50 for r in initial), default=0),
        queue95_ms=percentile([r["wait"] for r in jobs], 0.95),
    )


def measure(case, lab, g, work, tables):
    ids = asdict(case)
    require(g["case"] == ids, "Case mismatch")
    items = [score(case, o, row, lab) for o, row in zip(case.offers(), g["rows"], strict=True)]
    seconds = max(r["finish"] for r in items) / 1000
    for h in range(2):
        worker = lane_work(case, lab, h, g, items, work[h])
        if worker:
            tables["workers"].append(dict(**ids, **worker))
    (target,) = [r for r in items if r["role"] == "target"]
    existing = [r for r in items if r["role"] in ("existing", "return", "fallback_blocker")]
    abandoned = [r for r in items if r["abandoned"]]
    tables["groups"].append(
        dict(
            **ids,
            **summary(items, seconds),
            prime_ms=g["prepare_ms"],
            target_won=target["won"],
            target_status=target["status"],
            target_hit=target["hit"],
            target_lane=target["lane"],
            target_attempts=target["attempts"],
            target_route_ms=target["route_ms"],
            target_submit_ms=target["wait"],
            target_remaining_ms=target["remaining_ms"],
            target_ttft_ms=target["ttft"],
            target_latency_ms=target["finish"] - target["at"],
            abandoned_prefill=sum(r["prompt"] - r["hit"] for r in abandoned),
            abandoned_output=sum(r["output"] for r in abandoned),
            existing_wins=sum(r["won"] for r in existing),
            existing_offers=len(existing),
            existing_misses=sum(r["ok"] and r["hit"] == 0 for r in existing),
        )
    )
    return items, seconds


def latency_deltas(results):
    """Compare visible answers against the same repeat, placement and background traffic."""

    def key(r):
        return tuple(r[k] for k in ("rep", "prefix", "depth", "busy", "policy"))

    healthy = {key(r): r for r in results if r["fault"] == "healthy"}
    for r in results:
        baseline = None if r["fault"] == "terminated" else healthy[key(r)]
        visible = baseline and r["target_status"] == baseline["target_status"] == 200
        for field in ("target_ttft_ms", "target_latency_ms"):
            r[field + "_vs_healthy"] = r[field] - baseline[field] if visible else None


def paired(results):
    keys = ["prefix", "depth", "busy", "fault"]
    grouped = defaultdict(dict)
    for r in results:
        key = tuple(r[k] for k in keys)
        group = grouped[key]
        index = r["rep"], r["policy"]
        require(index not in group, "Duplicate policy")
        group[index] = r
    for key, group in grouped.items():
        require(len(group) == len(SEEDS) * len(POLICIES), "Unpaired policies")
        for policy in ("warm", "cold"):
            records = []
            for rep in range(len(SEEDS)):
                value = group[rep, policy]
                record = dict(zip(keys, key, strict=True), rep=rep, policy=policy)
                passed = True
                for control in ("reject", "wait"):
                    other = group[rep, control]
                    require(
                        value["offers"] == other["offers"]
                        and value["existing_offers"] == other["existing_offers"],
                        "Unmatched offers",
                    )
                    for field in (
                        "target_won",
                        "wins",
                        "rate",
                        "existing_wins",
                        "target_latency_ms",
                    ):
                        record[f"{field}_vs_{control}"] = value[field] - other[field]
                    passed &= (
                        value["target_won"] > other["target_won"]
                        and value["rate"] > other["rate"]
                        and value["existing_wins"] >= other["existing_wins"]
                    )
                records.append(dict(**record, passed=int(passed)))
            count = sum(r["passed"] for r in records)
            for r in records:
                yield dict(**r, repeats_passed=count, accepted=int(count >= 2))


def fallback_timeline(windows):
    """Pool matched unrelated arrivals over eligible refusals and both primary depths."""
    for key, items in sorted(windows.items()):
        prefix, busy, policy, role, at = key
        times = [r["ttft"] for r in items if r["ttft"] is not None]
        require(len(items) == 18, "Incomplete recovery sweep")
        yield dict(
            prefix=prefix,
            busy=busy,
            policy=policy,
            role=role,
            at_ms=at,
            offers=len(items),
            wins=sum(r["won"] for r in items),
            hits=sum(r["hit"] == 1024 for r in items),
            ttft50_ms=percentile(times, 0.5),
            ttft95_ms=percentile(times, 0.95),
            queue50_ms=percentile([r["wait"] for r in items if r["wait"] is not None], 0.5),
        )


def reduce_trials(runs, tokenizer, dest):
    from tokenizers import Tokenizer

    require(sha(tokenizer) == TOKENIZER, "Wrong tokenizer")
    lab = Client(None, None, None, Tokenizer.from_file(str(tokenizer)))
    found = restore(runs)
    tables = defaultdict(list)
    groups = defaultdict(list)
    elapsed = defaultdict(float)
    windows = defaultdict(list)
    for tag, conditions in matrix():
        pair = found[tag]
        _, steps = verify_cell(pair, "tight")
        work = [[(1056, 1)], [(1056, 1)]]
        for c in conditions:
            items, seconds = measure(c, lab, read(pair[0] / f"{c.name}.json.gz"), work, tables)
            if c.fault in ("saturation", "429", "503"):
                for r in items:
                    if r["role"] in ("existing", "return"):
                        windows[c.prefix, c.busy, c.policy, r["role"], r["at"]].append(r)
            for rep in (c.rep, "pooled"):
                for field in ("kind", "role"):
                    for value in sorted({r[field] for r in items}):
                        k = c.prefix, c.depth, c.busy, c.fault, c.policy, rep, field, value
                        groups[k].extend(r for r in items if r[field] == value)
                        elapsed[k] += seconds
        for lane, log in enumerate(steps):
            expected = check_steps(log, work[lane])
            logged = sum(s[2] + s[4] for s in log)
            require(0 <= expected - logged <= 2, "Unexplained final scheduler gap")
            tables["schedules"].append(
                dict(
                    cell=tag,
                    lane=lane,
                    requests=len(work[lane]),
                    expected_tokens=expected,
                    logged_tokens=logged,
                    missing_final=expected - logged,
                    iterations=len(log),
                )
            )
        print("Verified", tag, len(conditions), "groups")
    for key, items in groups.items():
        ids = dict(
            zip(
                ("prefix", "depth", "busy", "fault", "policy", "rep", "by", "value"),
                key,
                strict=True,
            )
        )
        tables["delivery"].append(dict(**ids, **summary(items, elapsed[key])))
    latency_deltas(tables["groups"])
    tables["timeline"] = list(fallback_timeline(windows))
    tables["comparisons"] = list(paired(tables["groups"]))
    dest.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        write(dest / f"{name}.csv", table)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("dest", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    reduce_trials(args.runs, args.tokenizer, args.dest)
