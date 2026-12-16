"""Matched long-prefix trials and a direct replay of two Phase 1 load groups."""

import argparse
import asyncio
import hashlib
import json
import random
import time
from pathlib import Path

import httpx
from prefix_cache_report import CFG, MODES, stage_metrics, total
from trial import CONFIG, GEN, persist, run_group, sample, write


def tokens(length, repeat, suffix_id):
    # Exact Qwen token IDs avoid text/template boundary drift between cache modes.
    rng = random.Random(f"{CFG['seed']}/{length}/{repeat}")
    prefix = rng.choices(range(1000, 9000), k=length)
    suffix = [9000 + suffix_id, *rng.choices(range(100, 800), k=CFG["suffix_tokens"] - 1)]
    return prefix + suffix


def body(ids):
    return {
        "model": "qwen",
        "prompt": ids,
        "add_special_tokens": False,
        "temperature": 0,
        "ignore_eos": True,
        "max_tokens": CFG["output_tokens"],
        "stream": True,
        "stream_options": {"include_usage": True},
        "return_token_ids": True,
    }


async def snapshot(client, mode):
    response = await client.get(GEN + "/metrics")
    response.raise_for_status()
    metrics = response.text
    if mode == "lmcache":
        response = await client.get("http://127.0.0.1:8003/metrics")
        response.raise_for_status()
        metrics += "\n" + response.text
    return metrics


async def settled_snapshot(client, mode, before, requests, label):
    # The engine can publish scheduler statistics after the HTTP stream finishes.
    initial = total(before, "vllm:request_success_total") or 0
    for _ in range(40):
        after = await snapshot(client, mode)
        count = total(after, "vllm:request_success_total")
        if count is not None and count - initial == requests:
            return after
        await asyncio.sleep(0.25)
    raise RuntimeError(f"Engine counters did not settle after {label}")


async def measure(client, out, mode, length, repeat, stage, indices):
    directory = out / mode / f"p{length}-r{repeat}-{stage}"
    directory.mkdir(parents=True)
    payloads = [body(tokens(length, repeat, i)) for i in indices]
    before = await snapshot(client, mode)
    (directory / "before.prom").write_text(before)
    start = time.perf_counter()
    rows = await asyncio.gather(*(sample(client, GEN, p, kind="completion") for p in payloads))
    elapsed = time.perf_counter() - start
    for row, payload in zip(rows, payloads, strict=True):
        row["input_sha256"] = hashlib.sha256(json.dumps(payload["prompt"]).encode()).hexdigest()
        if row["ok"]:
            usage = row["usage"]
            ids = [t for event in row["events"] for t in event["ids"]]
            if (
                usage["prompt_tokens"] != len(payload["prompt"])
                or usage["completion_tokens"] != CFG["output_tokens"]
                or len(ids) != CFG["output_tokens"]
            ):
                row.update(ok=False, error="Input, completion or streamed token count mismatch")
    write(directory, "requests.json", rows)
    if not all(row["ok"] for row in rows):
        raise RuntimeError(f"Invalid stream in {directory}")
    after = await settled_snapshot(client, mode, before, len(rows), directory.name)
    (directory / "after.prom").write_text(after)
    result = dict(
        mode=mode,
        prefix_tokens=length,
        repeat=repeat,
        stage=stage,
        concurrency=len(rows),
        elapsed_s=elapsed,
    )
    result.update(stage_metrics(before, after, rows))
    write(directory, "group.json", result)


async def run(client, out, mode):
    if mode == "calibration":
        for name, words in CONFIG["prompt_words"].items():
            # Exact historical c1 group: 32 requests plus an excluded warm-up.
            await run_group(client, out, f"calibration-{name}", "fixed", 1, words, 0)
        return
    # Exclude engine first-request overhead and initialize completion counters.
    before = await snapshot(client, mode)
    warm = await sample(client, GEN, body(tokens(256, -1, 0)), kind="completion")
    write(out, f"{mode}-warmup.json", warm)
    if not warm["ok"]:
        raise RuntimeError(warm)
    await settled_snapshot(client, mode, before, 1, "warmup")
    for repeat in range(CFG["repeats"]):
        for length in CFG["prefix_tokens"]:
            await measure(client, out, mode, length, repeat, "prime", [0])
            next_id = 1
            for concurrency in CFG["resident_concurrency"]:
                indices = range(next_id, next_id + concurrency)
                await measure(
                    client, out, mode, length, repeat, f"resident-c{concurrency}", indices
                )
                next_id += concurrency
            if mode != "off":
                response = await client.post(
                    GEN + "/reset_prefix_cache", params={"reset_external": "false"}
                )
                response.raise_for_status()
            await measure(client, out, mode, length, repeat, "probe", [next_id])
            print(f"{mode}: {length} tokens, repeat {repeat + 1}", flush=True)
        persist(out)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("calibration", *MODES))
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    async with httpx.AsyncClient(timeout=240, trust_env=False) as client:
        await run(client, args.out, args.mode)


if __name__ == "__main__":
    asyncio.run(main())
