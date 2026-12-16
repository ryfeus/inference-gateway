"""Replay a balanced subset of Phase 21 arrival schedules on two live replicas."""

import asyncio
import gzip
import json
import sys
from pathlib import Path

import httpx
from arrival_trial import PATHS, WIDTH, body, design, offers
from overhead_cases import Case, require
from overhead_proxy import now
from overhead_trial import counter, issue, metrics, prime, serve, settle, stats

BLOCKS = 12


def matrix(rep):
    return (item for item in design(rep) if item[0] < BLOCKS)


def validate_usage(data, jobs):
    require(data["primed"] == [12 * 528] * 2, "Unexpected priming")
    for row, job in zip(data["rows"], jobs, strict=True):
        usage = row["usage"]
        require(
            row["key"] == job["key"]
            and row["status"] == 200
            and row["done"]
            and usage["prompt_tokens"] == 528
            and usage["completion_tokens"] == 8
            and usage["prompt_tokens_details"]["cached_tokens"] == 512,
            "Unmatched cache or completion",
        )
    for a, b in zip(data["before"], data["after"], strict=True):
        for name, expected in (
            ("request_success_total", 12),
            ("generation_tokens_total", 96),
            ("prefix_cache_hits_total", 12 * 512),
        ):
            require(counter(b, name) - counter(a, name) == expected, f"Counter drift: {name}")
        require(
            not counter(b, "num_requests_running") and not counter(b, "num_requests_waiting"),
            "Worker did not drain",
        )


async def wave(c, urls, gateway, rep, block, span, path):
    jobs = offers(rep, block, span)
    bodies = [body(j) for j in jobs]
    case = Case(rep, "warm", WIDTH, path)
    prep = now()
    primed = await prime(c, urls, jobs)
    prime_ms = (now() - prep) * 1000
    if path == "forward":
        (await c.post(gateway + "/prepare/" + case.name)).raise_for_status()
    before = await metrics(c, urls)
    start = now() + 0.005
    async with asyncio.TaskGroup() as group:
        calls = [
            group.create_task(issue(c, urls, gateway, case, j, b, start + j["at"] / 1000))
            for j, b in zip(jobs, bodies, strict=True)
        ]
    trace = await stats(c, gateway, WIDTH) if path == "forward" else {}
    after = await settle(c, urls, before, [12, 12])
    return dict(
        id=[rep, block, span, path],
        start=start,
        rows=[t.result() for t in calls],
        primed=primed,
        prime_ms=prime_ms,
        trace=trace,
        before=before,
        after=after,
        end=now(),
    )


async def capture(origins, gateway, rep, root):
    limits = httpx.Limits(max_keepalive_connections=80, keepalive_expiry=120)
    async with httpx.AsyncClient(timeout=125, limits=limits, trust_env=False) as c:
        for path in PATHS:
            await wave(c, origins, gateway, rep, -1, 0, path)
        for i, (block, span, path) in enumerate(matrix(rep)):
            data = await wave(c, origins, gateway, rep, block, span, path)
            with gzip.open(root / f"wave-{i:03d}.json.gz", "xt", compresslevel=3) as f:
                json.dump(data, f, separators=(",", ":"), allow_nan=False)
            validate_usage(data, offers(rep, block, span))
            if i % 6 == 5:
                print("complete", rep, block, flush=True)
        for url in origins:
            (await c.get(url + "/health")).raise_for_status()


if __name__ == "__main__":
    first, second, tag, folder = sys.argv[1:]
    origins = [f"http://{h}:8001" for h in (first, second)]
    rep = int(tag.split("-")[1])
    with serve(origins, rep) as gateway:
        asyncio.run(capture(origins, gateway, rep, Path(folder)))
