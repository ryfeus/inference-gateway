"""Phase 22 one-worker capacity. Regenerate the held-out Phase 18 token payloads."""

import asyncio
import json
import random
import sys
import time
from pathlib import Path

import httpx
from overload import workload
from scheduling import measured, reset


def jobs(rep, level):
    if rep not in range(3) or level not in (1, 2):
        raise ValueError("Unknown service cell")
    rng = random.Random(f"order-False-{rep}-interactive")
    source = workload(rep)
    groups = {kind: [j for j in source if j["kind"] == kind] for kind in ("routing", "interactive")}
    for rows in groups.values():
        rng.shuffle(rows)
    for i in range(4 * level):
        for kind in rng.sample(tuple(groups), 2):
            job = groups[kind][i]
            yield dict(
                uid=f"{kind}-{i}", at=i * 1000, kind=kind, sha=job["sha256"], payload=job["payload"]
            )


def design(rep):
    for level in (2, 1) if rep == 1 else (1, 2):
        for state in ("cold", "retained"):
            yield level, state


async def capture(client, rep, level, state):
    offers = list(jobs(rep, level))
    if state == "cold":
        await reset(client)
    epoch = time.monotonic() + 0.1

    async def send(job):
        while (left := epoch + job["at"] / 1000 - time.monotonic()) > 0:
            await asyncio.sleep(left)
        start = time.monotonic()
        row = await measured(client, job["payload"])
        return dict(
            uid=job["uid"],
            sha=job["sha"],
            at=job["at"],
            start_ms=1000 * (start - epoch),
            end_ms=1000 * (time.monotonic() - epoch),
            result=row,
        )

    rows = await asyncio.gather(*(send(j) for j in offers))
    return dict(rep=rep, level=level, state=state, rows=rows)


async def run(rep, dest):
    async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
        for level, state in design(rep):
            data = await capture(client, rep, level, state)
            (dest / f"{level}-{state}.json").write_text(json.dumps(data, allow_nan=False))
            print("drained", rep, level, state, flush=True)


if __name__ == "__main__":
    asyncio.run(run(int(sys.argv[1]), Path(sys.argv[2])))
