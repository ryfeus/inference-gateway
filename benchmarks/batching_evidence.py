"""Phase 23 private archive and request audit. Clock comparisons stay on one host."""

import json
import tarfile
from collections import defaultdict, deque
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path

from batching_trial import SINGLE, routes, scenarios
from failover_report import score
from fleet_calibration import sha
from replication_report import TOKENIZER, reconcile
from residency_cases import KV_BYTES, LIMITS, SEEDS, digest
from residency_report import FIELDS, INPUTS, check_pool
from route_cases import placement, require, seeds, trace
from route_report import check_answer
from split_report import manifest


def matrix():
    for arm in SINGLE:
        yield (
            arm + "-0",
            [
                f"{'public' if n == 6144 else 'synthetic'}-{seed}-{n}"
                for seed in SEEDS
                for n in (2048, 4096, 8192, 6144)
            ],
        )
    for rep in range(3):
        for arm in ("tight", "spare"):
            yield f"{arm}-{rep}", list(routes(rep))
        for arm in ("refusals", "failure"):
            yield f"{arm}-{rep}", list(scenarios(rep, arm == "failure"))


def group_name(spec):
    if isinstance(spec, str):
        return spec
    if isinstance(spec, tuple):
        return "-".join(spec)
    return spec.name


def restore(runs):
    needed = dict(matrix())
    found = {}
    versions = {}
    for run in runs:
        source = run / "source.tar.gz"
        with tarfile.open(source) as bundle:
            names = bundle.getnames()
            require(
                len(names) == len(set(names))
                and {
                    "scripts/phase23-trial.sh",
                    "benchmarks/batching_observer.py",
                    "benchmarks/batching_trial.py",
                    "plans/phase23-batching.md",
                    "experiments/residency-window.json",
                }
                <= set(names),
                "Missing or repeated sources",
            )
            for name in names:
                data = bundle.extractfile(name).read()
                if name == "experiments/residency-window.json":
                    require(
                        digest(json.loads(data))
                        == "76cb97be6ba3245ed35231fc98ec85eec567144a2be6208634087ccb1a0f1495",
                        "Window drift",
                    )
                else:
                    path = Path(name)
                    require(
                        path.resolve().is_relative_to(Path.cwd())
                        and path.parts[0]
                        in ("scripts", "plans", "serving", "experiments", "benchmarks")
                        and path.read_bytes() == data,
                        "Source mismatch",
                    )
        pair = [run / role / "out" for role in ("trial", "peer")]
        for folder in pair:
            manifest(folder)
            require(
                (folder / "source-sha256.txt").read_text().strip() == sha(source)
                and (folder / "exit-code.txt").read_text().strip() == "0",
                "Failed or wrong source",
            )
            for name in (
                "model.sha256",
                "models.env",
                "scheduler.txt",
                "block_pool.txt",
                "version.txt",
            ):
                require(
                    versions.setdefault(name, sha(folder / name)) == sha(folder / name),
                    "Host drift",
                )
            require(
                "NVIDIA L4" in (folder / "gpu.txt").read_text()
                and (folder / "model.sha256").read_text().split()[0] == TOKENIZER
                and (folder / "models.env").read_bytes() == Path("serving/models.env").read_bytes()
                and (folder / "version.txt").read_text().split()[0] == "0.35.0",
                "Host mismatch",
            )
        for tag in {p.name for folder in pair for p in folder.iterdir() if p.is_dir()}:
            require(tag in needed and tag not in found, "Unexpected or repeated cell")
            arm = tag.split("-")[0]
            dirs = [folder / tag for folder in pair[: 1 if arm in SINGLE else 2]]
            expected = {group_name(c) + ".json.gz" for c in needed[tag]}
            if arm in ("tight", "spare"):
                expected.add("calibration.json.gz")
            require({p.name for p in dirs[0].glob("*.json.gz")} == expected, "Partial cell")
            for path in dirs:
                check_engine(path, arm)
            if arm == "failure":
                require(
                    (dirs[0] / "stopped.txt").read_text().strip() == "exited 137"
                    and int((dirs[0] / "first-token").read_text()) > 0,
                    "No primary exit proof",
                )
            found[tag] = dirs
    require(found.keys() == needed.keys(), "Incomplete experiment")
    return found


def check_engine(path, arm):
    config = json.loads((path / "config.json").read_bytes())["vllm_config"]
    model, cache, sched = (config[k + "_config"] for k in ("model", "cache", "scheduler"))
    kv = KV_BYTES if arm in SINGLE else ((16 + int(arm == "spare")) * 1024 + 128) * 147456
    require(
        model["dtype"] == "torch.bfloat16"
        and model["enforce_eager"]
        and model["max_model_len"] == (16640 if arm in SINGLE else 8448)
        and cache["cache_dtype"] == "auto"
        and cache["block_size"] == 64
        and cache["enable_prefix_caching"] == (arm != "off")
        and cache["kv_cache_memory_bytes"] == kv
        and cache["num_gpu_blocks"] == kv // (64 * 147456)
        and sched["max_num_seqs"] == 8
        and sched["max_num_batched_tokens"] == 2048
        and sched["enable_chunked_prefill"]
        and not config.get("kv_transfer_config")
        and (path / "engine.log").stat().st_size > 0,
        "Invalid engine",
    )


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def journal(path, arm, count):
    intervals = [[]]
    for event in lines(path / "queue.jsonl"):
        if event.get("reset"):
            intervals.append([])
        else:
            intervals[-1].append(event)
    if arm in SINGLE:
        require(len(intervals) == 1 + 2 * count, "Wrong residency reset count")
        return intervals[1::2]
    if arm in ("tight", "spare"):
        require(len(intervals) == count + 3 and not intervals[-1], "Wrong routing reset count")
        return intervals[2:-1]
    require(len(intervals) == count + 1, "Wrong failover reset count")
    return intervals[1:]


def observe(steps, primes, jobs):
    waiting = defaultdict(deque)
    previous = 0
    for event in steps:
        stamp = event["ns"]
        require(
            stamp >= previous
            and 1 <= event["width"] <= 8
            and len(event["first"]) <= event["width"] <= event["tokens"] <= 2048,
            "Invalid scheduler step",
        )
        previous = stamp
        for key, since in event["first"]:
            require(0 < since <= stamp, "Negative queue time")
            waiting[key].append((stamp - since) / 1e6)
    for row in [*primes, *sorted(jobs, key=lambda r: r["submitted"])]:
        q = waiting[row["sha"]]
        require(q, "Missing scheduler admission")
        row["queue"] = q.popleft()
    require(not any(waiting.values()), "Unmatched scheduler admission")
    return max((e["width"] for e in steps), default=0)


def audit_worker(g, h, steps, items, dead=False):
    primes = g.get("primed", [[]])[h]
    jobs = [r for r in items if r["lane"] == h and r["submitted"] is not None]
    width = observe(steps, primes, jobs)
    scheduled = sum(s["tokens"] for s in steps) - sum(r["usage"]["prompt_tokens"] for r in primes)
    stats = dict(
        lane=h,
        peak_width=width,
        scheduled=scheduled,
        prime_ms=sum(r["service"] for r in primes),
        prime_tokens=sum(r["usage"]["prompt_tokens"] for r in primes),
    )
    if dead:
        require(len(jobs) == 1 and not g["after"][h], "Ambiguous lost worker")
        return dict(stats, computed=None, preemptions=None)
    usage = reconcile(g["before"][h], g["after"][h], jobs)
    expected = usage["computed"] + usage["output"] - usage["completed"]
    require(
        scheduled >= expected
        and (scheduled == expected or usage["preemptions"] > 0 or any(not j["ok"] for j in jobs)),
        "Scheduler work disagreement",
    )
    return dict(stats, computed=usage["computed"], preemptions=usage["preemptions"])


def residency(g, arm, tag, pool, tokenizer):
    rows = g["rows"]
    desc = [{k: r[k] for k in FIELDS} for r in rows]
    key = "refresh" if arm == "refresh" else "offers"
    require(digest(desc) == INPUTS[tag][key], "Changed residency offers")
    check_pool(arm, tag, g, pool)
    items = []
    for r in rows:
        response = r["response"]
        require(0 <= r["at"] <= r["sent"] < r["end"], "Offer clock")
        item = dict(
            seq=r["name"],
            role=r["role"],
            sha=r["sha"],
            lane=0,
            submitted=1000 * r["sent"],
            finish=1000 * r["end"],
            at=1000 * r["at"],
            ok=int(response["ok"]),
            prompt=r["prompt"],
            hit=0,
            output=0,
            ttft=None,
            gaps=[],
            won=0,
        )
        if response["ok"]:
            usage = response["usage"]
            hit = usage["prompt_tokens_details"]["cached_tokens"]
            events = [e for e in response["events"] if e["ids"]]
            times = [e["ms"] for e in events]
            require(
                usage["prompt_tokens"] == r["prompt"]
                and 0 <= hit < r["prompt"]
                and hit % 64 == 0
                and (arm != "off" or hit == 0)
                and len(events) == usage["completion_tokens"] == r["outputs"]
                and all(len(e["ids"]) == 1 for e in events)
                and times == sorted(times)
                and 0 < times[0] <= times[-1] <= item["finish"] - item["submitted"] + 1,
                "Invalid stream",
            )
            ttft = times[0] + item["submitted"] - item["at"]
            valid = r["label"] is None or tokenizer.decode(events[0]["ids"]).strip() == r["label"]
            limits = LIMITS["routing" if r["role"] == "hot" else "interactive"]
            won = (
                valid
                and r["role"] != "refresh"
                and ttft <= limits["ttft_s"] * 1000
                and item["finish"] - item["at"] <= limits["completion_s"] * 1000
            )
            item.update(
                hit=hit,
                output=len(events),
                ttft=ttft,
                gaps=[b - a for a, b in pairwise(times)],
                won=int(won),
            )
        items.append(item)
    return items


def verify_primes(g, lab, expected):
    for h, keys in enumerate(expected):
        for r, (key, n) in zip(g["primed"][h], keys, strict=True):
            check_answer(r, n)
            _, label, sha = lab.prompt(n, key, 0)
            require(
                r["lane"] == h and r["label"] == label and r["sha"] == sha and r["hit"] == 0,
                "Prime mismatch",
            )


def routing(g, lab, arm, rep, spec, control):
    order, policy, shock = spec
    require(
        (g["order"], g["policy"], g["shock"]) == spec
        and g["rep"] == rep
        and g["slots"] == 16 + int(arm == "spare"),
        "Route mismatch",
    )
    verify_primes(g, lab, [[(key, n) for key, n in lane] for lane in seeds(rep, order)])
    items = []
    for o, r in zip(trace(rep, order), g["rows"], strict=True):
        _, label, sha = lab.prompt(o.prefix, o.key, 100 + o.seq)
        lane = placement(o, policy, shock, r["estimates"], r["dispatch"])
        delay = o.phase == "trigger" and shock == "delay"
        status = "rejected" if lane is None else "delay" if delay else "ok"
        require(
            all(r[k] == v for k, v in asdict(o).items())
            and r["lane"] == lane
            and r["sha"] == sha
            and r["label"] == label
            and r["status"] == status
            and o.at <= r["dispatch"] <= r["finish"],
            "Invalid route or input",
        )
        ok = status == "ok"
        latency = r["finish"] - o.at
        if lane is not None:
            require(
                r["dispatch"] <= r["start"] <= r["finish"]
                and r["service"] <= r["finish"] - r["start"] + 0.01,
                "Impossible service",
            )
        if ok:
            check_answer(r, o.prefix)
            require(lab.tokenizer.decode([r["output"]]).strip() == r["answer"], "Incorrect label")
        if o.phase == "trigger":
            if delay:
                require(
                    g["pause"] == control
                    and r["service"] >= control
                    and all(
                        x["start"] >= r["finish"]
                        for x in g["rows"]
                        if x["lane"] == lane and x["seq"] > r["seq"]
                    ),
                    "Unmatched pause",
                )
            else:
                require(r["hit"] == (0 if shock == "cold" else o.prefix), "Wrong trigger residency")
        items.append(
            dict(
                seq=o.seq,
                role=o.phase,
                lane=lane,
                sha=sha,
                submitted=r["start"] if ok else None,
                finish=r["finish"],
                at=o.at,
                ok=int(ok),
                prompt=o.prefix + 32,
                hit=r.get("hit", 0),
                output=int(ok),
                ttft=latency if ok else None,
                gaps=[],
                won=int(ok and r["correct"] and latency <= o.deadline),
            )
        )
    return items


def failover(g, lab, case):
    require(asdict(case) == g["case"], "Changed scenario")
    verify_primes(g, lab, [case.prime(0), case.prime(1)])
    items = []
    for o, row in zip(case.offers(), g["rows"], strict=True):
        item = score(case, o, row, lab)
        item["sha"] = row["sha"]
        if o.safe:
            first = row["attempts"][0]
            require(
                first["depth"] == case.depth, "Target did not encounter registered primary load"
            )
        items.append(item)
    return items


def interruption(case, rows):
    (target,) = [r for r in rows if r["role"] == "target"]
    (attempt,) = target["attempts"]
    events = attempt["events"]
    require(
        attempt["lane"] == 0
        and attempt["submitted"] is not None
        and attempt["committed"] is not None
        and events,
        "Missing committed primary",
    )
    elapsed = target["finish"] - target["at"]
    remaining = 10000 - elapsed
    clean = (
        target["error"] in ("RemoteProtocolError", "ReadError", "ReadTimeout", "JSONDecodeError")
        and target["status"] == 0
        and not attempt["complete"]
        and 0 < len(events) < target["outputs"]
        and remaining >= 0
    )
    return dict(
        rep=case.rep,
        mode=case.mode,
        tokens=sum(len(ids) for _, ids in events),
        elapsed_ms=elapsed,
        after_first_ms=target["finish"] - events[0][0],
        remaining_ms=remaining,
        error=target["error"],
        terminal=int(attempt["complete"]),
        clean_error=int(clean),
    )
