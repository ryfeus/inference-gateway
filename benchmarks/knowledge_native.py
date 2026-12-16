"""Measure native cold and seeded QA plus exact Phase 5 first-offer replays."""

import argparse
import asyncio
import csv
import hashlib
import json
import random
import time
from pathlib import Path

import httpx
from trial import GEN, sample, write

from knowledge import CFG, DOCS, digest, namespace, questions, score, segments, select

PHASE5 = Path("results/2026-12-10-l4-overload/requests.csv")
LIMITS = json.loads(Path("experiments/overload.json").read_text())["classes"]["interactive"]


async def complete(client, ids, salt, limit, force=False):
    payload = dict(
        model="qwen",
        prompt=ids,
        add_special_tokens=False,
        temperature=0,
        ignore_eos=force,
        max_tokens=limit,
        stream=True,
        stream_options={"include_usage": True},
        return_token_ids=True,
    )
    if salt:
        payload["cache_salt"] = salt
    row = await sample(client, GEN, payload, kind="completion")
    if not row["ok"]:
        raise RuntimeError(row["error"])
    usage = row["usage"]
    if usage["prompt_tokens"] != len(ids) or not usage["completion_tokens"]:
        raise ValueError("Unexpected token usage")
    if force and usage["completion_tokens"] != limit:
        raise ValueError("Incomplete fixed-length replay")
    if sum(len(e["ids"]) for e in row["events"]) != usage["completion_tokens"]:
        raise ValueError("Stream token counts disagree with final usage")
    details = usage.get("prompt_tokens_details") or {}
    if details.get("cached_tokens") is None:
        raise ValueError("Missing native cache-hit evidence")
    row["cached"] = details["cached_tokens"]
    row["prompt_hash"] = digest(ids)
    return row


async def reset(client):
    r = await client.post(GEN + "/reset_prefix_cache")
    r.raise_for_status()


async def replay(client, out):
    specs = json.loads(Path("experiments/scheduling.json").read_text())["classes"]
    with PHASE5.open() as file:
        refs = [r for r in csv.DictReader(file) if r["policy"] == "unbounded" and r["seq"] == "0"]

    def ids(seed, n):
        return random.Random(seed).choices(range(1000, 19000), k=n)

    results = []
    for ref in refs:
        await reset(client)
        rep = int(ref["repeat"])
        shared = {}
        for name, spec in specs.items():
            shared[name] = ids(f"phase4/prefix/{rep}/{name}", spec["prefix"])
            await complete(client, shared[name] + [21111] * 16, None, 1, True)
        prefix = shared[ref["kind"]] if int(ref["expected_cached"]) else []
        prompt = prefix + ids(f"phase5/{rep}/0", int(ref["input"]) - len(prefix))
        if hashlib.sha256(json.dumps(prompt).encode()).hexdigest() != ref["sha256"]:
            raise ValueError("Phase 5 replay input changed")
        measured = await complete(client, prompt, None, int(ref["output"]), True)
        if measured["cached"] != int(ref["cached"]):
            raise ValueError("Phase 5 cache residency changed")
        results.append(dict(reference=ref, measured=measured))
    write(out, "phase5-replay.json", results)


async def ask(client, q, mode, stage, sem, tokenizer, scope, salt):
    async with sem:
        if stage == "cold":
            await reset(client)
        start = time.perf_counter()
        names = select(q, mode, scope)
        parts = segments(tokenizer, names, q["text"])
        prep = (time.perf_counter() - start) * 1000
        row = await complete(client, sum(parts, []), salt, CFG["output_tokens"])
        row.update(
            qid=q["id"],
            docs=names,
            prep_ms=prep,
            prefix_tokens=sum(map(len, parts[:-1])),
            **score(q, names, row["text"]),
        )
        row["slo"] = (
            row["ttft_ms"] + prep <= 1000 * LIMITS["ttft_s"]
            and row["latency_ms"] + prep <= 1000 * LIMITS["completion_s"]
        )
        return row


async def run(client, out, model, revision, tokenizer):
    scope = CFG["scope"]
    salt = namespace(revision, revision, "base", scope)
    qs = questions()
    other_scope = namespace(revision, revision, "base", "wetland-crew")
    # Probe a long identical prefix so the hybrid backend can checkpoint its state.
    ids = sum(segments(tokenizer, select(qs[0], "pack", scope), "Name one station."), [])
    await reset(client)
    isolation = [await complete(client, ids, s, 1) for s in [salt, salt, other_scope]]
    write(out, f"{model}-scope-probe.json", isolation)
    if isolation[0]["cached"] or isolation[1]["cached"] <= 0 or isolation[2]["cached"]:
        raise ValueError(f"Scope isolation probe failed for {model}")
    for repeat in range(CFG["repeats"]):
        order = qs[repeat:] + qs[:repeat]
        for mode in ["rag", "pack"] if repeat % 2 == 0 else ["pack", "rag"]:
            for stage, concurrency in [("cold", 1), *(("seeded", c) for c in CFG["concurrency"])]:
                tag = f"{model}-{mode}-{stage}-c{concurrency}-r{repeat}"
                await reset(client)
                seeds = []
                if stage == "seeded":
                    lists = (
                        [[name] for name in DOCS]
                        if mode == "rag"
                        else [
                            select(next(q for q in qs if q["domain"] == d), mode, scope)
                            for d in CFG["domains"]
                        ]
                    )
                    for names in lists:
                        seed = segments(tokenizer, names, "End of reference material.")
                        seeds.append(await complete(client, sum(seed, []), salt, 1))
                sem = asyncio.Semaphore(concurrency)

                before = await client.get(GEN + "/metrics")
                before.raise_for_status()
                start = time.perf_counter()
                rows = await asyncio.gather(
                    *(ask(client, q, mode, stage, sem, tokenizer, scope, salt) for q in order)
                )
                elapsed = time.perf_counter() - start
                if stage == "cold":
                    elapsed = sum(r["prep_ms"] + r["latency_ms"] for r in rows) / 1000
                after = await client.get(GEN + "/metrics")
                after.raise_for_status()
                (out / (tag + "-before.prom")).write_text(before.text)
                (out / (tag + "-after.prom")).write_text(after.text)
                write(
                    out,
                    tag + ".json",
                    dict(
                        model=model,
                        mode=mode,
                        stage=stage,
                        concurrency=concurrency,
                        repeat=repeat,
                        elapsed_s=elapsed,
                        namespace=salt,
                        rows=rows,
                        seeds=seeds,
                    ),
                )
                print(tag, flush=True)


async def main():
    from transformers import AutoTokenizer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["generation", "hybrid"])
    parser.add_argument("revision")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    tokenizer = AutoTokenizer.from_pretrained("/models/" + args.model, local_files_only=True)
    async with httpx.AsyncClient(timeout=240, trust_env=False) as client:
        if args.model == "generation":
            await replay(client, args.out)
        await run(client, args.out, args.model, args.revision, tokenizer)


if __name__ == "__main__":
    asyncio.run(main())
