"""Run one pinned server arm. Raw counters and greedy traces remain in the private archive."""

import argparse
import asyncio
import gzip
import itertools
import json
import time
from pathlib import Path

import httpx
from prefix_cache import body, tokens
from prefix_cache_report import stage_metrics, total
from pressure_cases import CFG, CURRENT, LEGACY, MODES, digest, historical, labeled, shapes, trace
from trial import GEN, sample


async def counters(client, mode):
    text = (await client.get(GEN + "/metrics")).raise_for_status().text
    if mode == "lmcache":
        extra = await client.get("http://127.0.0.1:8080/metrics")
        text += "\n" + extra.raise_for_status().text
    return text


async def run(out, mode, client):
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file("/models/generation/tokenizer.json")

    def encode(text):
        return tokenizer.encode(text, add_special_tokens=False).ids

    server = await client.get(GEN + "/server_info", params={"config_format": "json"})
    (out / f"{mode}-settings.json").write_text(server.raise_for_status().text)

    async def request(ids, n, meta):
        row = await sample(client, GEN, dict(body(ids), max_tokens=n), kind="completion")
        if not row["ok"]:
            raise ValueError(row)
        output = [i for event in row["events"] for i in event["ids"]]
        if (
            len(output) != n
            or row["usage"]["prompt_tokens"] != len(ids)
            or row["usage"]["completion_tokens"] != n
        ):
            raise ValueError("Incomplete token stream")
        return dict(row, **meta, sha=digest(ids), output=output)

    async def group(kind, key, items, n=1, parallel=False):
        before = await counters(client, mode)
        start = time.perf_counter()
        if parallel:
            rows = await asyncio.gather(*(request(ids, n, meta) for ids, meta in items))
        else:
            rows = [await request(ids, n, meta) for ids, meta in items]
        seconds = time.perf_counter() - start
        target = (total(before, "vllm:request_success_total") or 0) + len(rows)
        for _ in range(80):
            after = await counters(client, mode)
            if total(after, "vllm:request_success_total") == target:
                break
            await asyncio.sleep(0.1)
        else:
            raise ValueError("Success counter failed to reconcile")
        with gzip.open(out / f"{mode}-metrics.jsonl.gz", "at") as f:
            print(json.dumps([kind, key, before, after]), file=f)
        stats = stage_metrics(before, after, rows)
        with (out / f"{mode}.jsonl").open("a") as f:
            print(
                json.dumps(dict(kind=kind, key=key, seconds=seconds, stats=stats, rows=rows)),
                file=f,
            )
        print(mode, kind, key, len(rows), round(seconds, 3), flush=True)

    def item(length, key, turn, category="tier"):
        prefix, tail, label = labeled(encode, length, key, turn)
        return prefix + tail, dict(label=label, category=category, item=key)

    await group("warm", "initial", [item(256, 9000, 0)])
    if mode in CURRENT:
        for (phase, sweep), events in itertools.groupby(trace(), lambda e: e[:2]):
            items = [
                item(CFG["prefix"], key, i + 100 * phase + 1000 * sweep, cat)
                for i, (_, _, cat, key) in enumerate(events)
            ]
            await group("pressure", f"{phase}-{sweep}", items)

    if mode in LEGACY:
        for length in CFG["lengths"]:
            if length < 256:
                continue
            for repeat in range(CFG["tier_repeats"]):
                key = f"{length}-{repeat}"
                identifier = 2000 + repeat + 10 * CFG["lengths"].index(length)
                for turn, kind in enumerate(("construct", "resident", "restore")):
                    if kind == "restore" and mode != "old-off":
                        reset = await client.post(
                            GEN + "/reset_prefix_cache", params={"reset_external": "false"}
                        )
                        reset.raise_for_status()
                    await group(kind, key, [item(length, identifier, turn)])

    for repeat in range(2):
        await group("prime", f"shape-{repeat}", [(tokens(4096, r, 0), {}) for r in (0, 9)])
        for name, batch in shapes():
            await group("shape", f"{repeat}-{name}", [(ids, {}) for ids in batch], 32, True)
    if mode in LEGACY:
        for name, batch in historical():
            length, rep = map(int, name.split("-"))
            await group("prime", name, [(tokens(length, rep, 0), {})])
            await group("historical", name, [(ids, {}) for ids in batch], 32, True)


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=MODES)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    async with httpx.AsyncClient(timeout=300, trust_env=False) as client:
        await run(args.out, args.mode, client)


if __name__ == "__main__":
    asyncio.run(main())
