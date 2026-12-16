"""Phase 8.6 on-device scheduler measurements. Run inside the Phase 8 container."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from statistics import median

import torch
from backend import Backend
from decision_cases import case, fingerprint
from decision_trial import validate
from dispatch_cases import BUDGETS, LENGTHS, PHASES, POLICIES, SHAPES, WINDOWS, WORKLOADS, offers
from registry import Fault, Registry
from scheduler import Costs, Scheduler
from tokenizers import Tokenizer
from trace_cases import FIXTURE

MIB = 2**20
clock = time.monotonic


@asynccontextmanager
async def worker(backend, budget=1024, scheduler=Scheduler, **options):
    store = Registry(backend.namespace, budget * MIB, 48, 900, cpu_limit=budget * MIB)
    s = scheduler(backend, store, **options)
    task = asyncio.create_task(s.run())
    try:
        yield s
    finally:
        s.stopping = True
        s.wake.set()
        await task
        if s.pending or s.active or store.snapshot()["leases"] or s.counts["worker_failures"]:
            raise RuntimeError("Scheduler failed to drain cleanly")
        for e in list(store.entries.values()):
            store.retire(e, "deletions")
        if store.entries or store.by_key:
            raise RuntimeError("Cache did not release all states")


async def drain(s):
    while s.active or s.pending:
        await asyncio.sleep(0.001)
    if s.registry.snapshot()["leases"]:
        raise RuntimeError("Lease left after drain")


def memory(backend):
    return dict(
        **backend.memory(),
        peak_allocated=torch.cuda.max_memory_allocated(),
        peak_reserved=torch.cuda.max_memory_reserved(),
        ooms=torch.cuda.memory_stats()["num_ooms"],
    )


def raw_case(tok, size, lane, n=1, k=8):
    return case((size, n, k, 1), lane, tok)[0]


async def calibration(backend, tok, emit):
    query, encoding, restore = [], [], []
    async with worker(backend, window=0) as s:
        for size in (1024, 4096):
            for tier in ("gpu", "cpu"):
                for n, k in ((1, 4), (4, 8)):
                    p = raw_case(tok, size, 17, n, k)
                    r = await s.register(p["state"], tier)
                    timings = []
                    for clients in (1, 4):
                        group = await asyncio.gather(
                            *(
                                s.decisions(r["state_id"], p["questions"], 1, None, "same")
                                for _ in range(clients)
                            )
                        )
                        t = group[0]["timing"]
                        timings.append(dict(clients=clients, **t))
                        if clients == 1 and n == 1 and tier == "gpu":
                            query.append(t["service_ms"])
                        if tier == "cpu":
                            restore.append(t["restore_ms"] / (r["bytes"] / MIB))
                    encoding.append(r["timing"]["encode_ms"] * 1024 / r["state_tokens"])
                    emit(
                        "calibration",
                        size=size,
                        tier=tier,
                        questions=n,
                        candidates=k,
                        state_tokens=r["state_tokens"],
                        encode_ms=r["timing"]["encode_ms"],
                        timings=timings,
                    )
                    s.registry.retire(s.registry.get(r["state_id"]), "deletions")
    return Costs(median(query), median(encoding), median(restore))


async def cancellation(backend, tok, repeat, emit):
    async with worker(backend, window=0) as s:
        p = raw_case(tok, 1024, 64)
        h = (await s.register(p["state"], "gpu"))["state_id"]

        async def submit():
            return await s.decisions(h, p["questions"], 0, None, "single")

        running = asyncio.create_task(submit())
        while s.active != "query":
            if running.done():
                raise RuntimeError("Missed active cancellation")
            await asyncio.sleep(0)
        queued = asyncio.create_task(submit())
        await asyncio.sleep(0)
        assert s.registry.snapshot()["leases"] == 2
        queued.cancel()
        running.cancel()
        await asyncio.gather(running, queued, return_exceptions=True)
        await drain(s)
        assert s.counts["queued_cancelled"] == s.counts["discarded"] == 1
        emit("withdrawal", repeat=repeat, worker=dict(s.counts), cache=s.registry.snapshot())


async def interference(backend, tok, repeat, emit):
    async with worker(backend, window=0) as s:
        p = raw_case(tok, 1024, 22)
        h = (await s.register(p["state"], "gpu"))["state_id"]
        for size in LENGTHS:
            text = raw_case(tok, size, repeat + 40)["state"]
            torch.cuda.reset_peak_memory_stats()
            cold = asyncio.create_task(s.register(text, "gpu"))
            while s.active != "encode":
                if cold.done():
                    await cold
                    raise RuntimeError("Missed encode start")
                await asyncio.sleep(0.0005)
            t0 = clock()
            q = await s.decisions(h, p["questions"], 0, None, "single")
            r = await cold
            emit(
                "blocking",
                repeat=repeat,
                size=size,
                tokens=r["state_tokens"],
                encode_ms=r["timing"]["service_ms"],
                elapsed_ms=(clock() - t0) * 1000,
                query=q["timing"],
                memory=memory(backend),
            )
            s.registry.retire(s.registry.get(r["state_id"]), "deletions")


async def batches(backend, tok, repeat, emit):
    payloads = [
        raw_case(tok, size, lane) for size, lane in ((1024, 1), (1024, 2), (2048, 3), (2048, 4))
    ]
    async with worker(backend) as s:
        refs = [(await s.enqueue("reference", (p, False)))["answers"]["ticket1"] for p in payloads]
        handles = [(await s.register(p["state"], "gpu"))["state_id"] for p in payloads]
        for mode in SHAPES:
            for label, window in WINDOWS.items():
                s.window = window / 1000
                s.adaptive = label == "adaptive"

                async def one(i, start, mode):
                    await asyncio.sleep(max(0, start + i * 0.001 - clock()))
                    idx = (0, 1, 2, 0, 3, 1, 2, 3)[i]
                    r = await s.decisions(handles[idx], payloads[idx]["questions"], 0, 2.0, mode)
                    return dict(
                        index=idx,
                        latency_ms=(clock() - start) * 1000 - i,
                        timing=r["timing"],
                        answer=r["answers"]["ticket1"],
                        reference=refs[idx],
                    )

                torch.cuda.reset_peak_memory_stats()
                start = clock()
                rows = await asyncio.gather(*(one(i, start, mode) for i in range(8)))
                emit(
                    "batch",
                    repeat=repeat,
                    mode=mode,
                    window=label,
                    seconds=clock() - start,
                    rows=rows,
                    memory=memory(backend),
                )


async def pressure(backend, states, repeat, emit):
    for tier in ("gpu", "cpu"):
        for budget in BUDGETS:
            async with worker(backend, budget=budget) as s:
                torch.cuda.reset_peak_memory_stats()
                peak = 0
                previous = {}
                for sweep in range(2):
                    hits = 0
                    for text in states:
                        a, b = await asyncio.gather(s.register(text, tier), s.register(text, tier))
                        if a["state_id"] != b["state_id"]:
                            raise ValueError("Duplicate registration mismatch")
                        if text in previous and previous[text] != a["state_id"]:
                            try:
                                s.registry.get(previous[text])
                            except Fault as exc:
                                assert exc.status == 404
                            else:
                                raise RuntimeError("Stale handle survived eviction")
                        previous[text] = a["state_id"]
                        hits += a["status"] == "hit"
                        peak = max(peak, s.registry.snapshot()["bytes"])
                    emit(
                        "pressure",
                        repeat=repeat,
                        tier=tier,
                        budget=budget,
                        sweep=sweep,
                        hits=hits,
                        states=len(states),
                        peak_bytes=peak,
                        cache=s.registry.snapshot(),
                        worker=dict(s.counts),
                        memory=memory(backend),
                    )
                s.registry.ttl = 0.02
                await asyncio.sleep(0.03)
                if s.registry.snapshot()["entries"]:
                    raise RuntimeError("TTL left idle entries")


async def ramp(
    backend,
    workload,
    events,
    cold,
    policy,
    costs,
    repeat,
    emit,
    *,
    scheduler=Scheduler,
    observe=None,
):
    async with worker(
        backend, max_queue=12, costs=costs, scheduler=scheduler, **POLICIES[policy]
    ) as s:
        handles = {}
        fill = clock()
        for e in events:
            if e["kind"] != "cold" and e["state"] not in handles:
                handles[e["state"]] = (await s.register(e["state"], "gpu"))["state_id"]
        fill_ms = (clock() - fill) * 1000
        initial = s.registry.snapshot()
        s.counts.clear()
        torch.cuda.reset_peak_memory_stats()

        async def send(e):
            await asyncio.sleep(max(0, start + e["at"] / 1000 - clock()))
            if observe is not None:
                observe(e, start)
            lag = (clock() - start) * 1000 - e["at"]
            row = dict(name=e["name"], phase=e["phase"], kind=e["kind"], at=e["at"], lag_ms=lag)
            try:
                if e["kind"] == "cold":
                    response = await s.register(cold[e["name"]], "gpu", 2)
                    row.update(
                        state_tokens=response["state_tokens"], registration=response["status"]
                    )
                else:
                    limit = max(0, (e["deadline"] - lag) / 1000)
                    call = s.decisions(
                        handles[e["state"]],
                        {"action": e["question"]},
                        int(e["kind"] != "urgent"),
                        max(0, limit - costs.query_ms / 1000),
                        "bucket",
                        limit,
                    )
                    if e["withdraw"] is None:
                        response = await call
                    else:
                        response = await asyncio.wait_for(
                            call, max(0, (e["withdraw"] - lag) / 1000)
                        )
                    row.update(answer=response["answers"]["action"], digest=e["digest"])
                row.update(status="ok", timing=response["timing"])
            except TimeoutError:
                row.update(status="withdrawn")
            except Fault as exc:
                if exc.status not in (503, 504):
                    raise
                row.update(
                    status="rejected"
                    if exc.status == 503
                    else "expired"
                    if "dispatch" in str(exc)
                    else "timeout",
                    reason=str(exc),
                )
            row["latency_ms"] = (clock() - start) * 1000 - e["at"]
            return row

        samples = []

        async def sample():
            duration = sum(p[0] for p in PHASES.values()) / 1000
            while clock() - start < duration:
                cache = s.registry.snapshot()
                samples.append(
                    dict(
                        at_ms=(clock() - start) * 1000,
                        queue=len(s.pending),
                        active=s.active,
                        leases=cache["leases"],
                        reserved=cache["gpu_reserved_bytes"],
                        resident=cache["gpu_resident_bytes"],
                        work_ms=sum(j.cost for j in s.pending),
                    )
                )
                await asyncio.sleep(0.02)

        start = clock()
        monitor = asyncio.create_task(sample())
        rows = await asyncio.gather(*(send(e) for e in events))
        await monitor
        await drain(s)
        seconds = clock() - start
        emit(
            "ramp",
            repeat=repeat,
            policy=policy,
            workload=workload,
            fill_ms=fill_ms,
            initial=initial,
            samples=samples,
            seconds=seconds,
            rows=rows,
            cache=s.registry.snapshot(),
            worker=dict(s.counts),
            memory=memory(backend),
        )


async def main(out):
    tok = Tokenizer.from_file("/models/decision/tokenizer.json")
    backend = Backend("/models/decision", os.environ["DEC_REV"], "loopback-lab")
    with (out / "dispatch.jsonl").open("w", buffering=1) as f:

        def emit(experiment, **data):
            f.write(json.dumps(dict(experiment=experiment, **data)) + "\n")
            print(experiment, data.get("repeat", ""), data.get("policy", ""), flush=True)

        async with worker(backend) as s:
            p = raw_case(tok, 1024, 0)
            r = await s.register(p["state"], "gpu")
            a = (await s.decisions(r["state_id"], p["questions"], 0, None, "same"))["answers"][
                "ticket1"
            ]
            validate(a["choice"], a["probabilities"], list(p["questions"]["ticket1"]["criteria"]))
            emit(
                "smoke",
                digest=fingerprint(p),
                fixture=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
                namespace=backend.namespace,
            )
        costs = await calibration(backend, tok, emit)
        emit("costs", **asdict(costs))
        streams = {w: offers(w) for w in WORKLOADS}
        cold = {
            e["name"]: raw_case(tok, e["length"], i + 80)["state"]
            for i, e in enumerate(streams["handoff"])
            if e["kind"] == "cold"
        }
        states = list(
            dict.fromkeys(e["state"] for e in streams["verification"] if e["kind"] != "cold")
        )
        async with worker(backend) as s:
            for workload, events in streams.items():
                for e in events:
                    if e["kind"] == "cold" or e["phase"] != "low":
                        continue
                    payload = dict(state=e["state"], questions={"action": e["question"]})
                    ref = await s.enqueue("reference", (payload, False))
                    emit(
                        "reference",
                        workload=workload,
                        name=e["name"],
                        digest=fingerprint(payload),
                        answer=ref["answers"]["action"],
                    )
        for repeat in range(2):
            await cancellation(backend, tok, repeat, emit)
            await interference(backend, tok, repeat, emit)
            await batches(backend, tok, repeat, emit)
            await pressure(backend, states, repeat, emit)
            for w, events in streams.items():
                for policy in POLICIES if repeat == 0 else reversed(POLICIES):
                    await ramp(backend, w, events, cold, policy, costs, repeat, emit)
        emit("drained", memory=memory(backend))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    asyncio.run(main(parser.parse_args().out))
