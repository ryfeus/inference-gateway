"""Paired vLLM routing probes and open-loop cache interventions on one client clock."""

import asyncio
import gzip
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from statistics import median

import httpx
from prefix_cache import body
from prefix_cache_report import stage_metrics, total
from pressure_cases import digest, labeled
from route_cases import (
    BLOCKERS,
    HOT,
    ORDERS,
    PRESSURE,
    ROUTERS,
    SIZES,
    Residency,
    choose_probe,
    placement,
    predict,
    require,
    seeds,
    trace,
)


def now():
    return 1000 * time.perf_counter()


def save(root, name, data):
    with gzip.open(root / (name + ".json.gz"), "wt") as f:
        json.dump(data, f, allow_nan=False)


async def wait(at):
    while (left := at - now()) > 0:
        await asyncio.sleep(left / 1000)


class Client:
    def __init__(self, client, urls, root, tokenizer):
        self.client, self.urls, self.root, self.tokenizer = client, urls, root, tokenizer

    def prompt(self, n, key, turn):
        head, tail, label = labeled(
            lambda s: self.tokenizer.encode(s, add_special_tokens=False).ids, n, key, turn
        )
        require(len(head) == n and len(tail) == 32, "Prompt size drift")
        payload = dict(body(head + tail), stream=False, max_tokens=1)
        del payload["stream_options"]
        return payload, label, digest(head + tail)

    async def request(self, h, item):
        payload, label, sha = item
        start = now()
        resp = await self.client.post(self.urls[h] + "/v1/completions", json=payload)
        resp.raise_for_status()
        result = resp.json()
        end = now()
        ids = result["choices"][0]["token_ids"]
        usage = result["usage"]
        n = len(payload["prompt"]) - 32
        require(
            len(ids) == usage["completion_tokens"] == 1 and usage["prompt_tokens"] == n + 32,
            "Invalid token count",
        )
        hit = usage["prompt_tokens_details"]["cached_tokens"]
        require(0 <= hit <= n and hit % 64 == 0, "Invalid hit")
        answer = self.tokenizer.decode(ids).strip()
        return dict(
            lane=h,
            sha=sha,
            label=label,
            answer=answer,
            correct=int(answer == label),
            output=ids[0],
            hit=hit,
            usage=usage,
            service=end - start,
            ttft_ms=end - start,  # Exactly one non-streamed output token.
        )

    async def reset(self):
        for url in self.urls:
            resp = await self.client.post(
                url + "/reset_prefix_cache", params={"reset_external": "false"}
            )
            resp.raise_for_status()

    async def metrics(self):
        return [
            (await self.client.get(url + "/metrics")).raise_for_status().text for url in self.urls
        ]

    async def calibration(self, rep, sizes):
        async def worker(h):
            rows = []
            for i, n in enumerate(sizes):
                for j in range(3):
                    key = 30000 + rep * 1000 + h * 200 + i * 10 + j
                    for warm in (False, True):
                        result = await self.request(h, self.prompt(n, key, int(warm)))
                        require(result["hit"] == (n if warm else 0), "Calibration residency")
                        rows.append(dict(prefix=n, warm=warm, **result))
            return rows

        await self.reset()
        data = await asyncio.gather(*(worker(h) for h in range(2)))
        save(self.root, "calibration", data)
        return [
            {
                (n, w): median(r["service"] for r in rows if r["prefix"] == n and r["warm"] == w)
                for n in sizes
                for w in (False, True)
            }
            for rows in data
        ]

    async def probes(self, rep, costs):
        rows = []
        for n in SIZES:
            for block in BLOCKERS:
                for h in (rep % 2, 1 - rep % 2):
                    await self.reset()
                    key = 50000 + rep * 100 + len(rows)
                    seed = await self.request(h, self.prompt(n, key, 11))
                    target = self.prompt(n, key, 12)
                    filler = self.prompt(block, key + 5000, 0) if block else None
                    start = now()
                    task = asyncio.create_task(self.request(h, filler)) if block else None
                    release = start + 10
                    await wait(release)
                    require(not task or not task.done(), "Blocker completed before probe")
                    decision = now()
                    choices = choose_probe(h, block, decision - start, n, costs)

                    async def run(lane, task=task, h=h, release=release, target=target):
                        if task and lane == h:
                            await task
                        sent = now()
                        result = await self.request(lane, target)
                        return dict(queue=sent - release, elapsed=now() - release, **result)

                    pair = await asyncio.gather(run(0), run(1))
                    require(
                        seed["hit"] == 0 and pair[h]["hit"] == n and pair[1 - h]["hit"] == 0,
                        "Probe residency",
                    )
                    rows.append(
                        dict(
                            warm=h,
                            prefix=n,
                            blocker=block,
                            decision=decision - start,
                            seed=seed,
                            choices=choices,
                            block=task.result() if task else None,
                            pair=pair,
                        )
                    )
            print("paired probes", n, len(rows), flush=True)
        save(self.root, "choices", rows)

    async def replay(self, rep, slots, order, policy, shock, costs, pause=None):
        items = trace(rep, order)
        prepared = [self.prompt(r.prefix, r.key, 100 + r.seq) for r in items]
        initial = seeds(rep, order)
        residents = [Residency(slots * 1024, group) for group in initial]
        pending = [[], []]
        locks = [asyncio.Lock(), asyncio.Lock()]
        out = [None] * len(items)
        await self.reset()

        async def prime(h):
            return [await self.request(h, self.prompt(n, key, 0)) for key, n in initial[h]]

        prime_start = now()
        primed = await asyncio.gather(prime(0), prime(1))
        priming_ms = now() - prime_start
        require(all(r["hit"] == 0 for group in primed for r in group), "Cache not empty")
        await asyncio.sleep(0.25)
        before = await self.metrics()
        epoch = now()

        async def serve(item, h, row):
            async with locks[h]:
                i = item.seq
                start = now() - epoch
                head = pending[h][0]
                require(head[0] == i, "FIFO order violation")
                pending[h][0] = (i, head[1], start)
                if item.phase == "trigger" and shock == "delay":
                    require(pause is not None and pause > 0, "Unmatched delay")
                    await wait(epoch + start + pause)
                    result = dict(status="delay", service=now() - epoch - start)
                else:
                    result = await self.request(h, prepared[i])
                    result["status"] = "ok"
                    residents[h].touch(item.key, item.prefix)
                pending[h].pop(0)
                out[i] = dict(row, start=start, finish=now() - epoch, **result)

        async with asyncio.TaskGroup() as group:
            for item in items:
                await wait(epoch + item.at)
                dispatch = now() - epoch
                estimates = predict(item, dispatch, pending, residents, costs)
                h = placement(item, policy, shock, estimates, dispatch)
                row = dict(
                    asdict(item),
                    dispatch=dispatch,
                    estimates=estimates,
                    lane=h,
                    sha=prepared[item.seq][2],
                    label=prepared[item.seq][1],
                )
                if h is None:
                    out[item.seq] = dict(row, status="rejected", finish=dispatch)
                else:
                    pending[h].append((item.seq, estimates[h]["service"], None))
                    group.create_task(serve(item, h, row))
        require(not any(pending) and all(out), "Undrained work")
        groups = [[r for r in out if r["lane"] == h and r["status"] == "ok"] for h in range(2)]
        for _ in range(60):
            after = await self.metrics()
            if all(
                total(b, "vllm:request_success_total") - total(a, "vllm:request_success_total")
                == len(rs)
                for a, b, rs in zip(before, after, groups, strict=True)
            ):
                break
            await asyncio.sleep(0.25)
        else:
            raise ValueError("Unreconciled requests")
        stats = [stage_metrics(a, b, rs) for a, b, rs in zip(before, after, groups, strict=True)]
        name = f"{order}-{policy}-{shock}"
        save(
            self.root,
            name,
            dict(
                rep=rep,
                slots=slots,
                order=order,
                policy=policy,
                shock=shock,
                pause=pause,
                primed=primed,
                priming_ms=priming_ms,
                rows=out,
                before=before,
                after=after,
                stats=stats,
            ),
        )
        print(
            name,
            "sent",
            sum(map(len, groups)),
            "hits",
            sum(r["hit"] for rs in groups for r in rs),
            flush=True,
        )
        return next((r["service"] for r in out if r["phase"] == "trigger"), None)


async def main(first, second, cell, path):
    from tokenizers import Tokenizer

    arm, number = cell.split("-")
    rep = int(number)
    slots = HOT + int(arm == "spare")
    urls = [f"http://{ip}:8001" for ip in (first, second)]
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        lab = Client(client, urls, Path(path), Tokenizer.from_file("/model/tokenizer.json"))
        for h in range(2):
            await lab.request(h, lab.prompt(1024, 90000 + h, 0))
        if arm == "probe":
            costs = await lab.calibration(rep, sorted(set(SIZES + BLOCKERS[1:])))
            await lab.probes(rep, costs)
            for policy in ROUTERS[rep:] + ROUTERS[:rep]:
                await lab.replay(rep, slots, "hotspot", policy, "clean", costs)
        else:
            costs = await lab.calibration(rep, [1024])
            for order in ORDERS[:: 1 if rep % 2 == 0 else -1]:
                for policy in PRESSURE[rep:] + PRESSURE[:rep]:
                    shocks = ("cold", "delay", "clean") if rep % 2 else ("clean", "cold", "delay")
                    pause = None
                    for shock in shocks:
                        ms = await lab.replay(
                            rep,
                            slots,
                            order,
                            policy,
                            shock,
                            costs,
                            pause if shock == "delay" else None,
                        )
                        if shock == "cold":
                            pause = ms


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
