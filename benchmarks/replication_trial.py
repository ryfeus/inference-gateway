"""Drive both replicas from one monotonic clock, including proactive prefills."""

import asyncio
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

import httpx
from prefix_cache import body
from prefix_cache_report import total
from pressure_cases import digest
from replication_cases import FREEZE, POLICIES, SLOTS, Router, inputs, prepare
from route_cases import require
from route_trial import Client, now, save, wait
from trial import sample


async def replay(lab, arm, policy, costs, offers, prompts):
    router = Router(policy, SLOTS[arm] * 1024, costs)
    await lab.reset()
    before = await lab.metrics()
    rows = []
    sequence = []
    epoch_wall = time.time()
    epoch = now()

    async def serve(row, request):
        lane = row["lane"]
        ids, label = prompts[request.seq]
        row["start"] = now() - epoch
        response = await sample(
            lab.client,
            lab.urls[lane],
            dict(body(ids), max_tokens=request.outputs),
            kind="completion",
        )
        row["finish"] = now() - epoch
        router.finish(request, lane, response["ok"])
        sequence.append(["end", request.seq])
        row.update(response=response, sha=digest(ids), label=label)
        if response["ok"]:
            tokens = [t for e in response["events"] for t in e["ids"]]
            row["first"] = lab.tokenizer.decode(tokens[:1]).strip()

    async with asyncio.TaskGroup() as tasks:
        for request in offers:
            await wait(epoch + request.at)
            dispatch = now() - epoch
            sequence.append(["offer", request.seq])
            for item, lane, estimates in router.place(request, dispatch):
                row = dict(asdict(item), lane=lane, dispatch=dispatch, estimates=estimates)
                rows.append(row)
                tasks.create_task(serve(row, item))
    require(not any(router.pending), "Unfinished service")
    for _ in range(100):
        after = await lab.metrics()
        if all(
            total(after[h], "vllm:request_success_total")
            - total(before[h], "vllm:request_success_total")
            == sum(r["lane"] == h and r["response"]["ok"] for r in rows)
            for h in range(2)
        ):
            break
        await asyncio.sleep(0.1)
    else:
        raise ValueError("Worker counters did not settle")
    save(
        lab.root,
        policy,
        dict(
            arm=arm,
            policy=policy,
            epoch=epoch_wall,
            rows=rows,
            sequence=sequence,
            before=before,
            after=after,
        ),
    )
    print(
        policy,
        len(offers),
        "offers",
        len(rows) - len(offers),
        "copies",
        round(max(r["finish"] for r in rows)),
        "ms",
        flush=True,
    )


async def main(first, second, cell, path):
    from tokenizers import Tokenizer

    arm, number = cell.split("-")
    rep = int(number)
    frozen = json.loads(FREEZE.read_text())
    tokenizer = Tokenizer.from_file("/model/tokenizer.json")
    window = json.loads(Path("experiments/residency-window.json").read_text())
    offers, prompts = prepare(
        arm, rep, lambda s: tokenizer.encode(s, add_special_tokens=False).ids, window
    )
    require(inputs(offers, prompts) == frozen["inputs"][cell], "Pre-run prompt digest mismatch")
    urls = [f"http://{ip}:8001" for ip in (first, second)]
    async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
        lab = Client(client, urls, Path(path), tokenizer)
        for h in range(2):
            await lab.request(h, lab.prompt(1024, 90000 + h, 0))
        await asyncio.sleep(0.5)
        for policy in POLICIES[rep:] + POLICIES[:rep]:
            await replay(lab, arm, policy, frozen["costs"], offers, prompts)
        await lab.reset()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
