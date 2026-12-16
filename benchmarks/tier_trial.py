"""Isolated Phase 20 client. Both workers share this client's monotonic timeline."""

import asyncio
import gzip
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

import httpx
from prefix_cache_report import total
from split_cases import require
from split_trial import request, snapshot
from tier_cases import Router, groups, offers


async def replay(client, urls, jobs, policy, scale=1.0):
    router = Router(policy)
    payloads = [o.payload(policy) for o in jobs]
    events = []
    rows = [None] * len(jobs)
    wall = time.time()
    epoch = time.perf_counter()

    def now():
        return (time.perf_counter() - epoch) * 1000

    async def send(o, lane):
        payload = payloads[o.seq]
        try:
            result = await request(client, urls, "tiers", lane, payload, lambda _: None)
        finally:
            router.finish(o.seq)
            events.append(("end", o.seq, now()))
        result["start_ms"] = (result.pop("start_s") - epoch) * 1000
        rows[o.seq] = dict(**asdict(o), sha=payload["sha"], priority=payload["priority"], **result)

    async with asyncio.TaskGroup() as tasks:
        for o in jobs:
            while (left := o.at * scale - now()) > 0:
                await asyncio.sleep(left / 1000)
            lane = router.issue(o)
            events.append(("offer", o.seq, now()))
            tasks.create_task(send(o, lane))
    require(not router.pending and all(rows), "Incomplete stream")
    return dict(rows=rows, events=events, wall=wall, seconds=events[-1][2] / 1000)


async def probe(client, urls, value):
    for lane in range(2):
        r = await request(
            client,
            urls,
            "tiers",
            lane,
            dict(prompt=[value] * 128, output=4, priority=0),
            lambda _: None,
        )
        require(sum(len(e["ids"]) for e in r["events"]) == 4, "Incomplete probe")


async def main(host, peer, cell, path):
    urls = [f"http://{ip}:8001" for ip in (host, peer)]
    mode, rep = cell.split("-")
    rep = int(rep)
    async with httpx.AsyncClient(timeout=360, trust_env=False) as client:
        await probe(client, urls, 1717)
        await asyncio.sleep(1)
        for policy, mix in groups(mode, rep):
            jobs = offers(mix, rep)
            for url in urls:
                (
                    await client.post(
                        url + "/reset_prefix_cache", params={"reset_external": "false"}
                    )
                ).raise_for_status()
            before = await snapshot(client, urls)
            data = await replay(client, urls, jobs, policy)
            counts = [sum(r["lane"] == h for r in data["rows"]) for h in range(2)]
            for _ in range(60):
                after = await snapshot(client, urls)
                if all(
                    total(b, "vllm:request_success_total") - total(a, "vllm:request_success_total")
                    == n
                    for a, b, n in zip(before, after, counts, strict=True)
                ):
                    break
                await asyncio.sleep(0.25)
            else:
                raise ValueError("Unexpected worker completions")
            data.update(cell=cell, policy=policy, mix=mix, before=before, after=after)
            with gzip.open(Path(path) / f"{policy}-{mix}.json.gz", "wt") as f:
                json.dump(data, f, allow_nan=False)
            print(cell, policy, mix, counts, round(data["seconds"], 3), flush=True)
        # Ensure delayed scheduler logs cover all scored responses on each host.
        await probe(client, urls, 1919)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
