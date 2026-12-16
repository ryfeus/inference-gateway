"""Replay paired open-loop arrivals against vLLM and experimental admission policies."""

import argparse
import asyncio
import contextlib
import hashlib
import heapq
import json
import random
import statistics
import time
from collections import Counter
from pathlib import Path

import httpx
from prefill_contention import metrics
from prefix_cache import body, settled_snapshot
from prefix_cache_report import total
from trial import GEN, sample, write

CFG = json.loads(Path("experiments/scheduling.json").read_text())
CLASSES = CFG["classes"]


def ids(seed, size):
    return random.Random(seed).choices(range(1000, 19000), k=size)


def prefix(kind, repeat):
    return ids(f"phase4/prefix/{repeat}/{kind}", CLASSES[kind]["prefix"])


def requests(repeat):
    result = []
    seen = Counter()
    for wave in CFG["waves"]:
        for offset, kind in enumerate(wave["classes"]):
            spec = CLASSES[kind]
            hot = (seen[kind] + repeat) % 2 == 0
            seen[kind] += 1
            shared = prefix(kind, repeat) if hot else []
            seq = len(result)
            tokens = shared + ids(f"phase4/{repeat}/{seq}", spec["input"] - len(shared))
            arrival = wave["start_s"] + offset * wave["spacing_s"]
            result.append(
                dict(
                    seq=seq,
                    kind=kind,
                    arrival=arrival,
                    deadline=arrival + spec["deadline_s"],
                    expected_cached=len(shared),
                    input=spec["input"],
                    output=spec["output"],
                    sha256=hashlib.sha256(json.dumps(tokens).encode()).hexdigest(),
                    payload={**body(tokens), "max_tokens": spec["output"]},
                )
            )
    return result


def select(policy, queue, now, admitted):
    def rank(r):
        if policy == "gateway-shortest":
            return (r["input"] - r["expected_cached"], r["seq"])
        if policy == "gateway-deadline":
            return (r["deadline"], r["seq"])
        if policy == "gateway-fair":
            if now - r["arrival"] >= CFG["overdue_s"]:
                return (0, r["seq"])
            return (1, admitted[r["kind"]], r["seq"])
        return (r["seq"],)

    return min(queue, key=rank)


async def reset(client):
    response = await client.post(GEN + "/reset_prefix_cache", params={"reset_external": "false"})
    response.raise_for_status()


async def measured(client, payload):
    row = await sample(client, GEN, payload, kind="completion", on_tokens=lambda _: None)
    if not row["ok"]:
        raise RuntimeError(f"Completion failed: {row.get('error')}")
    usage = row["usage"]
    if (
        usage["prompt_tokens"] != len(payload["prompt"])
        or usage["completion_tokens"] != payload["max_tokens"]
        or sum(len(e["ids"]) for e in row["events"]) != payload["max_tokens"]
    ):
        raise ValueError("Stream and usage counts disagree")
    if (usage.get("prompt_tokens_details") or {}).get("cached_tokens") is None:
        raise ValueError("Missing per-request cached-token usage")
    return row


async def prime(client, repeat):
    for kind in CLASSES:
        p = {**body(prefix(kind, repeat) + [21111] * 16), "max_tokens": 1}
        await measured(client, p)


async def calibration(client, out):
    # Separate measurements of cold and warm TTFT, isolated class E2E, and
    # cold tails of the same length as a warm request's uncached suffix.
    data = []
    for rep in range(2):
        for kind, spec in CLASSES.items():
            for variant in ("cold", "warm", "tail"):
                await reset(client)
                shared = prefix(kind, -10 - rep) if variant == "warm" else []
                if shared:
                    await measured(client, {**body(shared + [21111] * 16), "max_tokens": 1})
                size = spec["input"] - (spec["prefix"] if variant == "tail" else len(shared))
                prompt = shared + ids(f"cal/{kind}/{rep}/{variant}", size)
                p = {**body(prompt), "max_tokens": 1 if variant == "tail" else spec["output"]}
                r = await measured(client, p)
                cached = r["usage"]["prompt_tokens_details"]["cached_tokens"]
                if cached != len(shared):
                    raise ValueError(f"Unexpected isolated cached tokens: {cached}/{len(shared)}")
                data.append(
                    dict(
                        kind=kind,
                        variant=variant,
                        repeat=rep,
                        ttft=r["ttft_ms"] / 1000,
                        e2e=r["latency_ms"] / 1000,
                        cached=cached,
                        input=len(prompt),
                        output=p["max_tokens"],
                    )
                )
                write(out, "calibration.json", data)
        print(f"Isolated calibration {rep + 1}/2 complete", flush=True)


def costs(r, calibration):
    rows = [x for x in calibration if x["kind"] == r["kind"]]

    def med(variant, key):
        return statistics.median(x[key] for x in rows if x["variant"] == variant)

    warm = bool(r["expected_cached"])
    variant = "warm" if warm else "cold"
    prefill = med("tail" if warm else "cold", "ttft")
    # Warm path delta includes GPU-local prefix lookup and attending to the
    # cached context. External restoration is zero throughout this trial.
    return dict(
        prefill_s=prefill,
        warm_delta_s=med(variant, "ttft") - prefill,
        isolated_s=med(variant, "e2e"),
    )


def arrival_forecast(known, now):
    # FCFS reference forecast over eight lanes. Count elapsed service only
    # for earlier jobs whose estimated service start has already passed.
    lanes = [now] * CFG["slots"]
    for r in known:
        if r.get("finish_s", float("inf")) <= now:
            continue
        free = heapq.heappop(lanes)
        started = max(r.get("dispatch_s", r["prediction_start_s"]), r["prediction_start_s"])
        remaining = (
            max(0.001, r["isolated_s"] - max(0, now - started)) if free == now else r["isolated_s"]
        )
        heapq.heappush(lanes, free + remaining)
    return min(lanes) - now


async def trace(client, out, policy, rep, cal):
    d = out / f"{policy}-r{rep}"
    d.mkdir()
    await reset(client)
    prime_before = await metrics(client)
    await prime(client, rep)
    before = await settled_snapshot(client, "native", prime_before, len(CLASSES), "prime")
    health_rtt_ms = []
    for _ in range(5):
        probe_start = time.perf_counter()
        response = await client.get(GEN + "/health")
        response.raise_for_status()
        health_rtt_ms.append(1000 * (time.perf_counter() - probe_start))
    write(d, "health-rtt-ms.json", health_rtt_ms)
    (d / "before.prom").write_text(before)
    jobs = requests(rep)
    for r in jobs:
        r.update(costs(r, cal))
    native = policy.startswith("native-")
    limit = len(jobs) if native else CFG["slots"]
    waiting = []
    active = set()
    admitted = Counter()
    known = []
    pos = 0
    ordinal = 0
    epoch = time.perf_counter()

    def elapsed():
        return time.perf_counter() - epoch

    async def send(r):
        p = r["payload"].copy()
        if policy == "native-priority":
            p["priority"] = CLASSES[r["kind"]]["priority"]
        raw = await measured(client, p)
        r["finish_s"] = elapsed()
        r["first_s"] = raw["start_s"] - epoch + raw["ttft_ms"] / 1000
        r["cached"] = raw["usage"]["prompt_tokens_details"]["cached_tokens"]
        r["stream_start_s"] = raw["start_s"] - epoch
        write(d, f"stream-{r['seq']:02d}.json", raw)

    observations = []
    done = asyncio.Event()

    async def observe():
        missing = []
        async with httpx.AsyncClient(timeout=5, trust_env=False) as monitor:
            while not done.is_set():
                try:
                    snap = await metrics(monitor)
                except httpx.TransportError as exc:
                    missing.append(dict(t=elapsed(), reason=type(exc).__name__))
                else:
                    observations.append(
                        dict(
                            t=elapsed(),
                            engine_waiting=total(snap, "vllm:num_requests_waiting"),
                            engine_running=total(snap, "vllm:num_requests_running"),
                            admission_waiting=len(waiting),
                        )
                    )
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(done.wait(), timeout=0.5)
        write(d, "missing-queue-samples.json", missing)

    async with asyncio.TaskGroup() as group:
        group.create_task(observe())
        while pos < len(jobs) or waiting or active:
            active = {task for task in active if not task.done()}
            now = elapsed()
            while pos < len(jobs) and jobs[pos]["arrival"] <= now:
                r = jobs[pos]
                pos += 1
                r["observed_arrival_s"] = elapsed()
                q = arrival_forecast(known, r["observed_arrival_s"])
                prior_overheads = [x["selection_s"] for x in known if "selection_s" in x]
                r["predicted_selection_s"] = (
                    statistics.median(prior_overheads) if prior_overheads else 0
                )
                r["predicted_queue_s"] = q
                r["prediction_start_s"] = r["observed_arrival_s"] + q
                known.append(r)
                waiting.append(r)
            while waiting and len(active) < limit:
                start = time.perf_counter()
                r = select(policy, waiting, elapsed(), admitted)
                waiting.remove(r)
                r["selection_s"] = time.perf_counter() - start
                r["dispatch_s"] = elapsed()
                r["dispatch_order"] = ordinal
                admitted[r["kind"]] += 1
                ordinal += 1
                active.add(group.create_task(send(r)))
            timeout = max(0, jobs[pos]["arrival"] - elapsed()) if pos < len(jobs) else None
            if active:
                await asyncio.wait(active, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            elif timeout is not None:
                await asyncio.sleep(timeout)
        done.set()
    if not observations:
        raise ValueError("No successful queue observations")
    write(d, "queue-samples.json", observations)
    end = max(r["finish_s"] for r in jobs)
    after = await settled_snapshot(client, "native", before, len(jobs), policy)
    (d / "after.prom").write_text(after)

    def delta(k):
        return total(after, k) - total(before, k)

    counts = dict(
        hits=delta("vllm:prefix_cache_hits_total"),
        computed=delta("vllm:request_prefill_kv_computed_tokens_sum"),
        preemptions=delta("vllm:num_preemptions_total"),
        external=delta("vllm:external_prefix_cache_hits_total"),
    )
    for r in jobs:
        del r["payload"]
    write(d, "trace.json", dict(policy=policy, repeat=rep, elapsed_s=end, requests=jobs, **counts))
    if counts["external"] or any(r["cached"] < 0 or r["cached"] > r["input"] for r in jobs):
        raise ValueError("Unexpected cached-token evidence")
    print(f"{policy} repeat {rep + 1}: {len(jobs)} completed in {end:.1f}s", flush=True)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["calibration", *CFG["policies"]])
    parser.add_argument("out", type=Path)
    parser.add_argument("--repeat", type=int)
    args = parser.parse_args()
    async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10), trust_env=False) as client:
        resp = await client.get(GEN + "/server_info", params={"config_format": "json"})
        resp.raise_for_status()
        info = resp.json()["vllm_config"]
        sched = info["scheduler_config"]
        mode = args.mode
        settings = dict(
            policy=sched["policy"],
            slots=sched["max_num_seqs"],
            budget=sched["max_num_batched_tokens"],
            chunked=sched["enable_chunked_prefill"],
            window=sched["cache_aware_admission_window"],
            threshold=sched["cache_aware_admission_threshold"],
            apc=info["cache_config"]["enable_prefix_caching"],
            context=info["model_config"]["max_model_len"],
        )
        write(args.out, f"settings-{mode}.json", settings)
        if not (
            settings["policy"] == ("priority" if mode == "native-priority" else "fcfs")
            and settings["slots"] == CFG["slots"]
            and settings["budget"] == CFG["budget"]
            and settings["chunked"]
            and settings["apc"]
            and settings["context"] == CFG["context"]
            and settings["window"] == (CFG["cache_window"] if mode == "native-prefix" else 0)
            and (mode != "native-prefix" or settings["threshold"] == 0)
        ):
            raise ValueError(f"Unexpected settings: {settings}")
        warm_before = await metrics(client)
        await measured(client, {**body([123] * 48), "max_tokens": 1})
        await settled_snapshot(client, "native", warm_before, 1, "warmup")
        if mode == "calibration":
            await calibration(client, args.out)
        else:
            cal = json.loads((args.out / "calibration.json").read_text())
            await trace(client, args.out, mode, args.repeat, cal)


if __name__ == "__main__":
    asyncio.run(main())
