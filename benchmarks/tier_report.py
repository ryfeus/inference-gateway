"""Check paired Phase 20 evidence and compare prefill budgets at fixed placement rules."""

import argparse
import json
import math
import tarfile
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from statistics import mean

from fleet_calibration import sha
from fleet_report import write
from pressure_report import iterations
from replication_report import ROLES, TOKENIZER, reconcile, samples
from report import percentile
from route_report import read
from split_cases import LIMITS, require
from split_report import manifest
from tier_cases import BATCH, BURST_MS, LATENCY, MODES, Router, budgets, groups, offers, rotate


def matrix():
    for rep in range(3):
        for mode in rotate(MODES, rep):
            yield f"{mode}-{rep}", groups(mode, rep)


def restore(runs):
    expected = dict(matrix())
    cells = {}
    identity = {}
    for run in runs:
        source = run / "source.tar.gz"
        with tarfile.open(source) as archive:
            for name in (
                "benchmarks/tier_trial.py",
                "benchmarks/tier_cases.py",
                "benchmarks/split_trial.py",
                "benchmarks/scheduling.py",
                "benchmarks/prefix_cache.py",
                "experiments/scheduling.json",
                "experiments/overload.json",
                "plans/phase20-tier-budgets.md",
            ):
                require(
                    archive.extractfile(name).read() == Path(name).read_bytes(), "Source mismatch"
                )
        hosts = [run / k / "out" for k in ROLES]
        for h in hosts:
            manifest(h)
            require((h / "source-sha256.txt").read_text().strip() == sha(source), "Source digest")
            require(
                (h / "models.env").read_bytes() == Path("serving/models.env").read_bytes(),
                "Build drift",
            )
            for key in ("version.txt", "model.sha256", "gpu.txt"):
                data = (h / key).read_text()
                require(identity.setdefault(key, data) == data, "Unmatched replicas")
            require(
                "NVIDIA L4" in identity["gpu.txt"]
                and identity["version.txt"].split()[0] == "0.35.0"
                and identity["model.sha256"].split()[0] == TOKENIZER,
                "Runtime drift",
            )
        failed = any((h / "exit-code.txt").read_text().strip() != "0" for h in hosts)
        for tag in sorted({p.name for h in hosts for p in h.iterdir() if p.is_dir()}):
            require(tag in expected and tag not in cells, "Unexpected or repeated cell")
            pair = [h / tag for h in hosts]
            wanted = {f"{policy}-{mix}.json.gz" for policy, mix in expected[tag]}
            found = {p.name for p in pair[0].glob("*.json.gz")}
            if wanted != found or not all((p / "engine.log").exists() for p in pair):
                require(failed and found <= wanted, "Incomplete cell")
                continue
            cells[tag] = pair
    require(set(cells) == set(expected), "Missing configuration")
    return cells


def engine(folder, mode, h):
    c = json.loads((folder / "config.json").read_text())["vllm_config"]
    sch, cache, model = c["scheduler_config"], c["cache_config"], c["model_config"]
    require(
        model["enforce_eager"]
        and model["dtype"] == "torch.bfloat16"
        and model["max_model_len"] == 8448
        and not c.get("kv_transfer_config")
        and cache["cache_dtype"] == "auto"
        and cache["enable_prefix_caching"]
        and cache["block_size"] == 16
        and cache["num_gpu_blocks"] == 67616 // 16
        and cache["kv_cache_memory_bytes"] == 67616 * 147456
        and sch["max_num_seqs"] == 8
        and sch["enable_chunked_prefill"]
        and sch["max_num_batched_tokens"] == budgets(mode)[h]
        and sch["policy"] == ("priority" if mode.startswith("rank") else "fcfs"),
        "Configuration mismatch",
    )


def dispatch(data, rep):
    policy = data["policy"]
    jobs = offers(data["mix"], rep)
    router = Router(policy)
    rows = data["rows"]
    require(len(rows) == len(jobs), "Wrong request count")
    stamp = 0
    started = {}
    ended = {}
    for e, seq, t in data["events"]:
        require(0 <= seq < len(jobs) and math.isfinite(t) and t >= stamp, "Bad event clock")
        stamp = t
        r, o = rows[seq], jobs[seq]
        if e == "offer":
            require(t >= o.at and r["lane"] == router.issue(o), "Early or misrouted offer")
            started[seq] = t
        else:
            require(e == "end", "Unknown event")
            router.finish(seq)
            ended[seq] = t
    require(
        not router.pending and len(ended) == len(jobs) and data["seconds"] == stamp / 1000,
        "Invalid final drain",
    )
    for o, r in zip(jobs, rows, strict=True):
        payload = o.payload(policy)
        require(
            all(r[k] == v for k, v in asdict(o).items())
            and r["sha"] == payload["sha"]
            and r["priority"] == payload["priority"],
            "Offer drift",
        )
        usage = r["usage"]
        require(
            usage["prompt_tokens"] == o.size
            and usage["completion_tokens"] == o.output
            and usage["prompt_tokens_details"]["cached_tokens"] == 0,
            "Token usage or reuse",
        )
        start = r["start_ms"]
        finish = start + r["latency_ms"]
        require(started[o.seq] <= start < finish <= ended[o.seq] + 0.001, "Invalid request clock")
        times = []
        for chunk in r["events"]:
            require(chunk["ids"] and 0 <= chunk["ms"] <= r["latency_ms"], "Invalid stream")
            times.extend([start + chunk["ms"]] * len(chunk["ids"]))
        require(len(times) == o.output and times == sorted(times), "Broken stream")
        if o.wave == "ongoing":
            require(times[0] < BURST_MS < times[-1], "Incumbent not decoding at burst")
        first = times[0] - o.at
        latency = finish - o.at
        limit = LIMITS[o.kind]
        won = first <= 1000 * limit["ttft_s"] and latency <= 1000 * limit["completion_s"]
        yield dict(
            seq=o.seq,
            kind=o.kind,
            wave=o.wave,
            at_ms=o.at,
            lane=r["lane"],
            borrowed=int(policy == "adaptive" and r["lane"] != o.home),
            dispatch_ms=start - o.at,
            start_ms=start,
            finish_ms=finish,
            ttft_ms=first,
            second_ms=times[1] - o.at,
            first_gap_ms=times[1] - times[0],
            latency_ms=latency,
            won=int(won),
            starved=int(first > 30000),
            prompt=o.size,
            output=o.output,
            coalesced=o.output - len(r["events"]),
            times=times,
            ok=True,
            hit=0,
        )


def busy_ms(rows):
    """Length of the union, so overlapping requests never double charge capacity."""
    end = 0
    busy = 0
    for r in sorted(rows, key=lambda x: x["start_ms"]):
        busy += max(0, r["finish_ms"] - max(end, r["start_ms"]))
        end = max(end, r["finish_ms"])
    return busy


def window(rows):
    last = max(r["times"][0] for r in rows if r["wave"] in ("first", "batch"))
    incumbents = [r for r in rows if r["wave"] == "ongoing"]
    intervals = [
        b - a for r in incumbents for a, b in pairwise(r["times"]) if b >= BURST_MS and a <= last
    ]
    require(len(incumbents) == 4 and intervals and last >= BURST_MS, "No contention window")
    return dict(
        window_ms=last - BURST_MS,
        incumbents_at_end=sum(r["times"][-1] >= last for r in incumbents),
        gaps=len(intervals),
        over_100_ms=sum(v > 100 for v in intervals),
        over_200_ms=sum(v > 200 for v in intervals),
        over_800_ms=sum(v > 800 for v in intervals),
        stall95_ms=percentile(intervals, 0.95),
        worst_ms=max(intervals),
    )


def summary(rows, seconds):
    wins = sum(r["won"] for r in rows)
    gaps = [b - a for r in rows for a, b in pairwise(r["times"])]
    return dict(
        offers=len(rows),
        wins=wins,
        fraction=wins / len(rows),
        rate=wins / seconds,
        seconds=seconds,
        starved=sum(r["starved"] for r in rows),
        prompt=sum(r["prompt"] for r in rows),
        output=sum(r["output"] for r in rows),
        borrowed=sum(r["borrowed"] for r in rows),
        coalesced=sum(r["coalesced"] for r in rows),
        gap95_ms=percentile(gaps, 0.95),
        **{
            col + "_95_ms": percentile([r[col + "_ms"] for r in rows], 0.95)
            for col in ("ttft", "second", "first_gap", "latency", "dispatch")
        },
    )


def schedule(steps, workers, budget):
    require(
        steps
        and steps[0][0] == 0
        and all(0 < s[1] + s[3] <= 8 and 0 < s[2] + s[4] <= budget for s in steps),
        "Invalid batch or token budget",
    )
    cursor = 0
    # Partition consecutive drained groups by two independent counter totals.
    # No scored work may be missing. Only the unscored final probe may be truncated.
    for i, w in enumerate([None, *workers, None]):
        start = cursor
        context = w["computed"] if w else 128
        decode = w["output"] - w["completed"] if w else 3
        while (context or decode) and cursor < len(steps):
            _, _, prefill, _, generated = steps[cursor]
            context -= prefill
            decode -= generated
            require(min(context, decode) >= 0, "Excess or misclassified work")
            cursor += 1
        require(
            context == 0 and decode <= (2 if i == len(workers) + 1 else 0),
            "Missing scheduler positions",
        )
        part = steps[start:cursor]
        if w:
            w.update(
                iterations=len(part),
                max_batch=max(s[1] + s[3] for s in part),
                max_tokens=max(s[2] + s[4] for s in part),
                mixed_iterations=sum(bool(s[2] and s[4]) for s in part),
            )
    require(cursor == len(steps), "Trailing work")
    return dict(
        iterations=len(steps),
        context=sum(s[2] for s in steps),
        decode=sum(s[4] for s in steps),
        final_probe_missing=decode,
    )


def stats(rows, seconds):
    for label in ("all", "batch", "new", *LIMITS):
        if label == "all":
            selected = rows
        elif label == "batch":
            selected = [r for r in rows if r["kind"] in BATCH]
        elif label == "new":
            selected = [r for r in rows if r["wave"] != "ongoing"]
        else:
            selected = [r for r in rows if r["kind"] == label]
        yield dict(scope=label, **summary(selected, seconds))


def evaluate(tag, pair, devices=None):
    mode, number = tag.split("-")
    rep = int(number)
    by_lane = [[], []]
    for h, folder in enumerate(pair):
        engine(folder, mode, h)
    for policy, mix in groups(mode, rep):
        data = read(pair[0] / f"{policy}-{mix}.json.gz")
        require((data["cell"], data["policy"], data["mix"]) == (tag, policy, mix), "Wrong group")
        rows = list(dispatch(data, rep))
        seconds = data["seconds"]
        ids = dict(
            policy=policy, mix=mix, budget="equal" if budgets(mode)[0] == 2048 else "split", rep=rep
        )
        for h in range(2):
            jobs = [r for r in rows if r["lane"] == h]
            work = reconcile(data["before"][h], data["after"][h], jobs)
            require(not work["preemptions"] and not work["local"], "Unexpected preemption or reuse")
            idle = seconds - busy_ms(jobs) / 1000
            require(-1e-6 <= idle <= seconds, "Invalid idle interval")
            util = []
            if devices is not None:
                util = [p for t, _, p in devices[h] if data["wall"] <= t < data["wall"] + seconds]
                require(util, "Missing device samples")
            by_lane[h].append(
                dict(
                    **ids,
                    lane=h,
                    tokens=budgets(mode)[h],
                    **work,
                    idle_s=idle,
                    seconds=seconds,
                    gpu_samples=len(util),
                    utilization=mean(util) if util else None,
                )
            )
        yield "raw", (ids, rows, seconds)
        for r in rows:
            yield (
                "requests",
                dict(**ids, **{k: v for k, v in r.items() if k not in ("ok", "times", "hit")}),
            )
        by_class = {s["scope"]: s for s in stats(rows, seconds)}
        for s in by_class.values():
            yield "delivery", dict(**ids, **s)
        idle = sum(w[-1]["idle_s"] for w in by_lane)
        yield (
            "groups",
            dict(
                **ids,
                **window(rows),
                offers=len(rows),
                wins=by_class["all"]["wins"],
                seconds=seconds,
                rate=by_class["all"]["rate"],
                starved=by_class["all"]["starved"],
                batch_wins=by_class["batch"]["wins"],
                batch_offers=by_class["batch"]["offers"],
                batch_rate=by_class["batch"]["rate"],
                batch_p95_ms=by_class["batch"]["latency_95_ms"],
                routing=by_class["routing"]["wins"],
                interactive=by_class["interactive"]["wins"],
                borrowed=by_class["all"]["borrowed"],
                idle_fraction=idle / (2 * seconds),
            ),
        )
    for h, folder in enumerate(pair):
        logged = iterations((folder / "engine.log").read_text())
        audit = schedule(logged, by_lane[h], budgets(mode)[h])
        yield "schedules", dict(cell=tag, lane=h, **audit)
        for w in by_lane[h]:
            yield "workers", w


def verdict(a, b):
    return int(
        b["stall95_ms"] < a["stall95_ms"]
        and b["batch_wins"] > a["batch_wins"]
        and b["batch_rate"] > a["batch_rate"]
        and all(b[k] >= a[k] for k in LATENCY)
    )


def comparisons(groups, raw):
    paired = defaultdict(dict)
    for r in groups:
        key = r["policy"], r["mix"], r["rep"]
        require(r["budget"] not in paired[key], "Duplicate group")
        paired[key][r["budget"]] = r
    scores = defaultdict(list)
    for (policy, mix, rep), pair in sorted(paired.items()):
        a, b = pair["equal"], pair["split"]
        changed = sum(
            x["lane"] != y["lane"]
            for x, y in zip(
                raw[policy, mix, "equal", rep][0], raw[policy, mix, "split", rep][0], strict=True
            )
        )
        require(policy == "adaptive" or not changed, "Unmatched placement")
        fields = (
            "stall95_ms",
            "worst_ms",
            "batch_wins",
            "batch_rate",
            "batch_p95_ms",
            "interactive",
            "routing",
            "starved",
            "rate",
            "idle_fraction",
        )
        scores[policy, mix].append(
            dict(
                policy=policy,
                mix=mix,
                rep=rep,
                changed=changed,
                **{k + "_delta": b[k] - a[k] for k in fields},
                passed=verdict(a, b),
            )
        )
    for matches in scores.values():
        require(len(matches) == 3, "Incomplete pairing")
        count = sum(r["passed"] for r in matches)
        for r in matches:
            yield dict(**r, repeats_passed=count, accepted=int(count >= 2))


def timing(host):
    last = None
    stamps = {}
    for line in (host / "host.log").read_text().splitlines():
        words = line.split()
        if len(words) != 3 or words[1] not in dict(matrix()):
            continue
        stamp, tag, event = words
        current = datetime.fromisoformat(stamp)
        if event == "launch":
            stamps[tag] = current
        elif event == "ready":
            yield dict(
                cell=tag,
                startup_s=(current - stamps[tag]).total_seconds(),
                after_previous_s=(current - last).total_seconds() if last else None,
            )
        elif event == "complete":
            last = current


def reduce_trials(runs, dest):
    cells = restore(runs)
    tables = defaultdict(list)
    raw = {}
    gpu = {}
    for tag, _ in matrix():
        pair = cells[tag]
        for folder in pair:
            h = folder.parent
            if h not in gpu:
                gpu[h] = list(samples(h))
        for name, r in evaluate(tag, pair, [gpu[f.parent] for f in pair]):
            if name == "raw":
                k, rows, seconds = r
                raw[k["policy"], k["mix"], k["budget"], k["rep"]] = (rows, seconds)
            else:
                tables[name].append(r)
    for run in runs:
        for h, role in enumerate(ROLES):
            for r in timing(run / role / "out"):
                if cells[r["cell"]][h].parent == run / role / "out":
                    tables["startup"].append(dict(lane=h, **r))
    require(len(tables["startup"]) == 24 and len(raw) == 72, "Incomplete timing or matrix")
    for policy, mix, budget in sorted({k[:3] for k in raw}):
        traces = [raw[policy, mix, budget, rep] for rep in range(3)]
        combined = [r for jobs, _ in traces for r in jobs]
        for s in stats(combined, sum(t for _, t in traces)):
            tables["delivery"].append(
                dict(policy=policy, mix=mix, budget=budget, rep="pooled", **s)
            )
    tables["comparisons"] = list(comparisons(tables["groups"], raw))
    dest.mkdir(parents=True, exist_ok=True)
    for name, records in tables.items():
        write(dest / f"{name}.csv", records)
        print(name, len(records))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    reduce_trials(args.runs, args.destination)
