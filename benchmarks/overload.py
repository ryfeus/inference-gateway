"""Replay finite, open-loop load ramps on the dedicated Phase 5 vLLM engine."""

import argparse
import asyncio
import contextlib
import csv
import hashlib
import heapq
import json
import statistics
import time
from collections import Counter
from pathlib import Path

import httpx
from prefill_contention import metrics
from prefix_cache import body, settled_snapshot
from prefix_cache_report import total
from scheduling import CLASSES, ids, measured, prefix, prime, reset
from trial import GEN, write

CFG = json.loads(Path("experiments/overload.json").read_text())
CAL = Path("results/2026-12-09-l4-scheduling/calibration.csv")
ORDER = ("background", "offline", "interactive", "routing")
GAUGES = ("num_requests_running", "num_requests_waiting", "kv_cache_usage_perc")
COUNTERS = (
    "num_preemptions_total",
    "prefix_cache_hits_total",
    "prefix_cache_queries_total",
    "request_prefill_kv_computed_tokens_sum",
    "request_queue_time_seconds_sum",
    "generation_tokens_total",
    "kv_block_lifetime_seconds_count",
)


def stages():
    start = 0
    for stage in CFG["stages"]:
        end = start + stage["offers"] * stage["spacing_s"]
        yield stage, start, end
        start = end


def workload(rep):
    with CAL.open() as f:
        calibration = list(csv.DictReader(f))
    jobs = []
    seen = Counter()
    for stage, start, _ in stages():
        for index in range(stage["offers"]):
            seq = len(jobs)
            kind = ORDER[(index + rep) % len(ORDER)]
            spec = CLASSES[kind]
            warm = (seen[kind] + rep) % 2 == 0
            seen[kind] += 1
            shared = prefix(kind, rep) if warm else []
            prompt = shared + ids(f"phase5/{rep}/{seq}", spec["input"] - len(shared))
            isolated = [
                r
                for r in calibration
                if r["kind"] == kind and r["variant"] == ("warm" if warm else "cold")
            ]
            jobs.append(
                dict(
                    seq=seq,
                    stage=stage["name"],
                    arrival=start + index * stage["spacing_s"],
                    kind=kind,
                    expected_cached=len(shared),
                    input=spec["input"],
                    output=spec["output"],
                    sha256=hashlib.sha256(json.dumps(prompt).encode()).hexdigest(),
                    isolated_ttft=statistics.median(float(r["ttft"]) for r in isolated),
                    isolated_e2e=statistics.median(float(r["e2e"]) for r in isolated),
                    payload={**body(prompt), "max_tokens": spec["output"]},
                )
            )
    return jobs


def charge(row, policy):
    return row["input"] + row["output"] - (row["expected_cached"] if policy == "cache-aware" else 0)


def rank(row, policy):
    if policy == "cache-aware":
        return row["input"] - row["expected_cached"], row["seq"]
    if policy == "priority-aware":
        return CLASSES[row["kind"]]["priority"], row["seq"]
    if policy == "deadline-aware":
        return row["arrival"] + CFG["classes"][row["kind"]]["ttft_s"], row["seq"]
    return (row["seq"],)


def rejection(row, policy, active, waiting, now):
    if policy == "unbounded":
        return None
    pending = [*active, *waiting]
    capacity = CFG["dispatch_slots"] + CFG["waiting_limit"]
    if len(pending) >= capacity:
        return "queue_full"
    if policy in {"token-budget", "cache-aware"} and (
        sum(charge(r, policy) for r in [*pending, row]) > CFG["outstanding_token_limit"]
    ):
        return "token_budget"
    if (
        policy == "priority-aware"
        and CLASSES[row["kind"]]["priority"] > 0
        and len(pending) >= capacity - CFG["priority_reserved"]
    ):
        return "priority_reservation"
    if policy == "deadline-aware":
        lanes = [max(now, r["dispatch"] + r["isolated_e2e"]) for r in active]
        lanes.extend([now] * (CFG["dispatch_slots"] - len(lanes)))
        heapq.heapify(lanes)
        for job in sorted([*waiting, row], key=lambda r: rank(r, policy)):
            start = heapq.heappop(lanes)
            if job is row:
                slo = CFG["classes"][job["kind"]]
                if (
                    start + job["isolated_ttft"] > job["arrival"] + slo["ttft_s"]
                    or start + job["isolated_e2e"] > job["arrival"] + slo["completion_s"]
                ):
                    return "predicted_deadline"
                break
            heapq.heappush(lanes, start + job["isolated_e2e"])
    return None


def expiry(row):
    return row["arrival"] + CFG["classes"][row["kind"]]["ttft_s"]


def fields(snap):
    result = {}
    for name in (*GAUGES, *COUNTERS):
        value = total(snap, "vllm:" + name)
        if value is None:
            raise ValueError(f"Missing vLLM metric {name}")
        result[name] = value
    return result


async def run(client, directory, policy, rep):
    jobs = workload(rep)
    await reset(client)
    warm_before = await metrics(client)
    await prime(client, rep)
    before = await settled_snapshot(client, "native", warm_before, len(CLASSES), "seed")
    (directory / "before.prom").write_text(before)
    fields(before)
    # Idle margins isolate measured steps in timestamped engine and GPU logs.
    await asyncio.sleep(3)
    wall = time.time()
    epoch = time.perf_counter()

    def elapsed():
        return time.perf_counter() - epoch

    active = {}
    waiting = []
    observations = []
    missing = []
    done = asyncio.Event()
    pos = 0

    async def observe():
        async with httpx.AsyncClient(timeout=4, trust_env=False) as monitor:
            while not done.is_set():
                try:
                    values = fields(await metrics(monitor))
                except httpx.TransportError as exc:
                    missing.append(dict(t=elapsed(), reason=type(exc).__name__))
                else:
                    observations.append(
                        dict(
                            t=elapsed(),
                            waiting=len(waiting),
                            in_flight=len(active),
                            offered=pos,
                            **values,
                        )
                    )
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(done.wait(), timeout=1)

    async def send(row):
        raw = await measured(client, row["payload"])
        row.update(
            state="completed",
            finish=elapsed(),
            first=raw["start_s"] - epoch + raw["ttft_ms"] / 1000,
            cached=raw["usage"]["prompt_tokens_details"]["cached_tokens"],
        )
        write(directory, f"stream-{row['seq']:02d}.json", raw)

    limit = len(jobs) if policy == "unbounded" else CFG["dispatch_slots"]
    async with asyncio.TaskGroup() as group:
        group.create_task(observe())
        while pos < len(jobs) or waiting or active:
            active = {task: row for task, row in active.items() if not task.done()}
            now = elapsed()
            if policy == "deadline-aware":
                for r in list(waiting):
                    if expiry(r) <= now:
                        waiting.remove(r)
                        r.update(state="cancelled", reason="expired_before_dispatch", finish=now)
            while pos < len(jobs) and jobs[pos]["arrival"] <= now:
                row = jobs[pos]
                pos += 1
                reason = rejection(row, policy, active.values(), waiting, now)
                row["seen"] = elapsed()
                if reason:
                    row.update(state="rejected", reason=reason, finish=elapsed())
                else:
                    row["accepted"] = elapsed()
                    waiting.append(row)
            while waiting and len(active) < limit:
                row = min(waiting, key=lambda r: rank(r, policy))
                waiting.remove(row)
                row["dispatch"] = elapsed()
                active[group.create_task(send(row))] = row
            wake = [jobs[pos]["arrival"]] if pos < len(jobs) else []
            if policy == "deadline-aware":
                wake.extend(expiry(r) for r in waiting)
            timeout = max(0, min(wake) - elapsed()) if wake else None
            if active:
                await asyncio.wait(active, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            elif timeout is not None:
                await asyncio.sleep(timeout)
        end = max(r["finish"] for r in jobs)
        horizon = max(end, list(stages())[-1][2])
        if elapsed() < horizon:
            await asyncio.sleep(horizon - elapsed())
        done.set()
    if not observations:
        raise ValueError("No native telemetry")
    completed = [r for r in jobs if r["state"] == "completed"]
    after = await settled_snapshot(client, "native", before, len(completed), policy)
    if total(after, "vllm:num_requests_waiting") or total(after, "vllm:num_requests_running"):
        raise ValueError("Engine did not drain")
    (directory / "after.prom").write_text(after)
    for r in jobs:
        del r["payload"]
    write(directory, "samples.json", observations)
    write(directory, "missing-samples.json", missing)
    data = dict(
        policy=policy,
        repeat=rep,
        wall_start=wall,
        elapsed=end,
        horizon=horizon,
        requests=jobs,
        before=fields(before),
        after=fields(after),
    )
    write(directory, "trace.json", data)
    print(
        f"{policy} repeat {rep + 1}: {len(completed)}/{len(jobs)} completed, {horizon:.1f}s",
        flush=True,
    )
    # Force delayed engine iteration logs out past two identifiable cold probes.
    # All probes occur after the measured trace, GPU interval and native snapshots.
    for size, output in ((157, 1), (173, 1), (191, 5)):
        prompt = ids(f"phase5/end/{policy}/{rep}/{size}", size)
        await measured(client, {**body(prompt), "max_tokens": output})
    await asyncio.sleep(3)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("policy", choices=CFG["policies"])
    parser.add_argument("repeat", type=int, choices=range(CFG["repeats"]))
    args = parser.parse_args()
    async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10), trust_env=False) as client:
        response = await client.get(GEN + "/server_info", params={"config_format": "json"})
        response.raise_for_status()
        conf = response.json()["vllm_config"]
        sc = conf["scheduler_config"]
        ob = conf["observability_config"]
        if not (
            sc["max_num_seqs"] == 8
            and sc["max_num_batched_tokens"] == 2048
            and sc["policy"] == "fcfs"
            and sc["enable_chunked_prefill"]
            and conf["cache_config"]["enable_prefix_caching"]
            and conf["model_config"]["max_model_len"] == 18432
            and ob["kv_cache_metrics"]
            and ob["enable_logging_iteration_details"]
            and ob["kv_cache_metrics_sample"] == 1
        ):
            raise ValueError("Unexpected Phase 5 engine settings")
        write(args.out, "settings.json", dict(scheduler=sc, observability=ob, context=18432))
        await run(client, args.out, args.policy, args.repeat)


if __name__ == "__main__":
    asyncio.run(main())
