"""Phase 10 native /generate replay. All source workloads come from earlier phases."""

import argparse
import asyncio
import gzip
import itertools
import json
import time
from pathlib import Path

import httpx
import prefill_contention as burst
import scheduling as schedule
from pressure_cases import CFG, digest, labeled, trace
from trial import GEN, write

ARMS = ("radix", "hicache", "separate", "mixed", "lpm", "priority")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def native(ids, count, priority=None):
    params = dict(temperature=0, ignore_eos=True, max_new_tokens=count)
    payload = dict(input_ids=ids, stream=True, sampling_params=params)
    if priority is not None:
        payload["priority"] = priority
    return payload


async def generate(client, ids, count, priority=None, observed=None):
    """Read disjoint token deltas, retaining the server's terminal metadata."""
    payload = native(ids, count, priority)
    events = []
    meta = {}
    text = []
    done = False
    start = time.perf_counter()
    async with client.stream("POST", GEN + "/generate", json=payload) as response:
        if response.is_error:
            raise ValueError(
                f"Generation HTTP {response.status_code}: {(await response.aread())[:400]!r}"
            )
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
                break
            part = json.loads(data)
            if "error" in part:
                raise ValueError(part["error"])
            meta = part["meta_info"]
            delta = part.get("output_ids", [])
            if delta:
                events.append(dict(ms=(time.perf_counter() - start) * 1000, ids=delta))
                if observed:
                    observed(len(delta))
            text.append(part.get("text") or "")
    elapsed = (time.perf_counter() - start) * 1000
    require(done and meta.get("finish_reason"), "Incomplete stream")
    require(meta["prompt_tokens"] == len(ids), "Input length mismatch")
    require(
        meta["completion_tokens"] == sum(len(e["ids"]) for e in events) == count,
        "Output length mismatch",
    )
    return dict(
        start_s=start,
        events=events,
        latency_ms=elapsed,
        ttft_ms=events[0]["ms"],
        sha=digest(ids),
        text="".join(text),
        meta=meta,
        priority=priority,
    )


async def snapshot(client, root, key):
    response = await client.get(GEN + "/metrics")
    response.raise_for_status()
    with gzip.open(root / (key + ".prom.gz"), "wt") as f:
        f.write(response.text)


def pressure_inputs(encode):
    for (phase, sweep), events in itertools.groupby(trace(), lambda e: e[:2]):
        items = []
        for i, (_, _, category, key) in enumerate(events):
            head, tail, answer = labeled(encode, CFG["prefix"], key, i + 100 * phase + 1000 * sweep)
            items.append((head + tail, answer, category, key))
        yield phase, sweep, items


def restore_inputs(encode, repeat):
    key = 2000 + repeat + 10 * CFG["lengths"].index(4096)
    for stage, item, turn in [
        ("construct", key, 0),
        ("resident", key, 1),
        *(("displace", 4000 + repeat * 10 + n, 0) for n in range(5)),
        ("restore", key, 2),
    ]:
        head, tail, answer = labeled(encode, 4096, item, turn)
        yield stage, head + tail, answer


async def flush(client):
    (await client.post(GEN + "/flush_cache", params={"timeout": 20})).raise_for_status()


async def pressure(client, root, encode):
    head, tail, _ = labeled(encode, 256, 9000, 0)
    write(root, "warm.json", await generate(client, head + tail, 1))
    await snapshot(client, root, "before")
    for phase, sweep, items in pressure_inputs(encode):
        start = time.perf_counter()
        rows = []
        for ids, label, cat, key in items:
            row = await generate(client, ids, 1)
            rows.append(dict(row, label=label, category=cat, item=key))
        seconds = time.perf_counter() - start
        name = f"pressure-{phase}-{sweep}"
        write(root, name + ".json", dict(phase=phase, sweep=sweep, rows=rows, seconds=seconds))
        await snapshot(client, root, name)
        print(name, len(rows), round(seconds, 2))
    for rep in range(CFG["tier_repeats"]):
        await flush(client)
        rows = []
        for stage, ids, label in restore_inputs(encode, rep):
            rows.append(dict(await generate(client, ids, 1), stage=stage, label=label))
        write(root, f"restore-{rep}.json", rows)
        print("restore", rep, rows[-1]["meta"].get("cached_tokens_details"))


async def wave(client, root, tokenizer, rep, case):
    active, arrivals = burst.payloads(0 if case == "solo" else 4, rep)
    if case == "quiet":
        arrivals = []
    for p in active:
        text = tokenizer.apply_chat_template(
            p["messages"], tokenize=False, add_generation_prompt=True
        )
        p["prompt"] = tokenizer.encode(text, add_special_tokens=False)
        require(len(p["prompt"]) == 112, "Incumbent template changed")
    counts = [0] * len(active)
    ready = [asyncio.Event() for _ in active]

    async def send(i, p):
        def observe(n):
            counts[i] += n
            if counts[i] >= burst.CFG["release_after_tokens"]:
                ready[i].set()

        row = await generate(
            client, p["prompt"], p["max_tokens"], observed=observe if "messages" in p else None
        )
        row["input_sha256"] = digest(p.get("messages", p["prompt"]))
        return row

    await snapshot(client, root, "before")
    async with asyncio.TaskGroup() as group:
        incumbents = [group.create_task(send(i, p)) for i, p in enumerate(active)]
        async with asyncio.timeout(180):
            await asyncio.gather(*(event.wait() for event in ready))
        at_release = counts.copy()
        require(
            all(n < burst.CFG["incumbent_output_tokens"] for n in at_release),
            "Incumbent finished early",
        )
        release = time.perf_counter()
        incoming = [group.create_task(send(i, p)) for i, p in enumerate(arrivals)]
    write(
        root,
        "streams.json",
        dict(incumbents=[t.result() for t in incumbents], arrivals=[t.result() for t in incoming]),
    )
    write(
        root,
        "group.json",
        dict(condition=case, repeat=rep, release_s=release, incumbent_tokens_at_release=at_release),
    )
    await snapshot(client, root, "after")
    print(case, rep, at_release)


async def interference(client, root):
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained("/models/generation", local_files_only=True)
    await generate(client, burst.payloads(0, -1)[1][0]["prompt"], 32)
    for rep in range(burst.CFG["repeats"]):
        cases = ["solo", "quiet", "mixed"]
        for case in cases[::-1] if rep % 2 else cases:
            path = root / f"c{0 if case == 'solo' else 4}-r{rep}-{case}"
            path.mkdir()
            await wave(client, path, tok, rep, case)


async def service(client, root, arm):
    for rep in range(schedule.CFG["repeats"]):
        path = root / f"r{rep}"
        path.mkdir()
        await flush(client)
        primes = []
        for kind in schedule.CLASSES:
            primes.append(await generate(client, schedule.prefix(kind, rep) + [21111] * 16, 1))
        write(path, "primes.json", primes)
        await snapshot(client, path, "before")
        jobs = schedule.requests(rep)

        async def send(job, epoch, path, rep):
            priority = schedule.CLASSES[job["kind"]]["priority"] if arm == "priority" else None
            row = await generate(client, job["payload"]["prompt"], job["output"], priority)
            finish = time.perf_counter() - epoch
            write(path, f"stream-{job['seq']:02d}.json", row)
            print(arm, rep, job["seq"], job["kind"], round(finish, 2))
            return dict(seq=job["seq"], arrival=job["arrival"], finish_s=finish)

        tasks = []
        epoch = time.perf_counter()
        async with asyncio.TaskGroup() as group:
            for job in jobs:
                await asyncio.sleep(max(0, epoch + job["arrival"] - time.perf_counter()))
                tasks.append(group.create_task(send(job, epoch, path, rep)))
        write(path, "trace.json", dict(epoch=epoch, requests=[t.result() for t in tasks]))
        await snapshot(client, path, "after")
        print("Finished", arm, rep)


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("arm", choices=ARMS)
    cli.add_argument("root", type=Path)
    args = cli.parse_args()
    root, arm = args.root, args.arm
    async with httpx.AsyncClient(timeout=1200, trust_env=False) as client:
        config = (await client.get(GEN + "/server_info")).raise_for_status().json()
        write(root, "settings.json", config)
        print(
            arm,
            {
                k: config.get(k)
                for k in (
                    "version",
                    "max_total_num_tokens",
                    "schedule_policy",
                    "page_size",
                    "enable_mixed_chunk",
                )
            },
        )
        await flush(client)
        if arm in ("radix", "hicache"):
            from tokenizers import Tokenizer

            tok = Tokenizer.from_file("/models/generation/tokenizer.json")
            await pressure(
                client, root, lambda text: tok.encode(text, add_special_tokens=False).ids
            )
        elif arm in ("mixed", "separate"):
            await interference(client, root)
        else:
            await service(client, root, arm)
        await snapshot(client, root, "final")


if __name__ == "__main__":
    asyncio.run(main())
