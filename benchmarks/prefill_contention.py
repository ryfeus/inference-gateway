"""Barrier-triggered long-prefill bursts with ongoing HTTP decode streams."""

import argparse
import asyncio
import hashlib
import json
import time
from pathlib import Path

import httpx
from prefix_cache import body, tokens
from prefix_cache_report import total
from trial import CONFIG, GEN, generation, run_group, sample, write

CFG = json.loads(Path("experiments/prefill-contention.json").read_text())


def label(engine):
    mode = "chunked" if engine["chunked"] else "unchunked"
    return f"{mode}-b{engine['budget']}-s{engine['slots']}"


def payloads(count, repeat):
    incumbents = [
        {
            **generation(CONFIG["prompt_words"]["short"], i + repeat * 32),
            "max_tokens": CFG["incumbent_output_tokens"],
        }
        for i in range(count)
    ]
    # These four token sequences exactly reproduce Phase 2's cache-off resident-c4 group.
    arrivals = [
        body(tokens(CFG["burst_prefix_tokens"], repeat, 2 + i)) for i in range(CFG["burst_size"])
    ]
    return incumbents, arrivals


async def metrics(client):
    response = await client.get(GEN + "/metrics")
    response.raise_for_status()
    return response.text


async def streams(client, directory, incumbents, arrivals):
    rows = {"incumbents": [None] * len(incumbents), "arrivals": [None] * len(arrivals)}
    ready = [asyncio.Event() for _ in incumbents]
    counts = [0] * len(incumbents)

    async def send(role, i, payload):
        def observed(n):
            if role == "incumbents":
                counts[i] += n
                if counts[i] >= CFG["release_after_tokens"]:
                    ready[i].set()

        kind = "generation" if role == "incumbents" else "completion"
        row = await sample(client, GEN, payload, kind=kind, on_tokens=observed)
        row["input_sha256"] = hashlib.sha256(
            json.dumps(payload.get("prompt", payload.get("messages"))).encode()
        ).hexdigest()
        rows[role][i] = row
        expected = 112 if role == "incumbents" else len(payload["prompt"])
        if (
            not row["ok"]
            or row["usage"]["prompt_tokens"] != expected
            or row["usage"]["completion_tokens"] != payload["max_tokens"]
            or sum(len(e["ids"]) for e in row["events"]) != payload["max_tokens"]
        ):
            raise ValueError(
                f"{role} request {i} failed count or stream validation: {row.get('error')}"
            )

    try:
        async with asyncio.TaskGroup() as group:
            for i, payload in enumerate(incumbents):
                group.create_task(send("incumbents", i, payload))
            if ready:
                async with asyncio.timeout(180):
                    await asyncio.gather(*(event.wait() for event in ready))
            at_release = counts.copy()
            if any(n >= CFG["incumbent_output_tokens"] for n in at_release):
                raise ValueError("An incumbent finished before release")
            release = time.perf_counter()
            for i, payload in enumerate(arrivals):
                group.create_task(send("arrivals", i, payload))
    finally:
        write(directory, "streams.json", rows)
    return {"release_s": release, "incumbent_tokens_at_release": at_release}


async def group_run(client, root, count, repeat, condition):
    directory = root / f"c{count}-r{repeat}-{condition}"
    directory.mkdir()
    incumbents, arrivals = payloads(count, repeat)
    if condition == "quiet":
        arrivals = []
    before = await metrics(client)
    (directory / "before.prom").write_text(before)
    timing = await streams(client, directory, incumbents, arrivals)
    requests = len(incumbents) + len(arrivals)
    for _ in range(50):
        after = await metrics(client)
        finished = total(after, "vllm:request_success_total")
        if (
            finished is not None
            and finished - (total(before, "vllm:request_success_total") or 0) == requests
        ):
            break
        await asyncio.sleep(0.2)
    else:
        raise ValueError(f"Request counters did not settle for {directory.name}")
    (directory / "after.prom").write_text(after)

    def delta(metric):
        a, b = total(before, metric), total(after, metric)
        return b - a if a is not None and b is not None else None

    computed = delta("vllm:request_prefill_kv_computed_tokens_sum")
    expected = count * 112 + sum(len(p["prompt"]) for p in arrivals)
    hits = delta("vllm:prefix_cache_hits_total")
    external = delta("vllm:external_prefix_cache_hits_total")
    preemptions = delta("vllm:num_preemptions_total")
    write(
        directory,
        "group.json",
        dict(
            **timing,
            condition=condition,
            repeat=repeat,
            incumbents=count,
            prompt_tokens=expected,
            computed_tokens=computed,
            local_hits=hits,
            external_hits=external,
            preemptions=preemptions,
        ),
    )
    if hits != 0 or external != 0 or computed is None or computed < expected:
        raise ValueError(f"Cold-prefill counters failed for {directory.name}")


async def run_engine(client, out, engine):
    root = out / label(engine)
    root.mkdir()
    response = await client.get(GEN + "/server_info", params={"config_format": "json"})
    response.raise_for_status()
    config = response.json()["vllm_config"]
    scheduler = config["scheduler_config"]
    effective = {
        k: scheduler[k]
        for k in (
            "enable_chunked_prefill",
            "max_num_batched_tokens",
            "max_num_seqs",
            "policy",
            "long_prefill_token_threshold",
        )
    }
    effective["prefix_caching"] = config["cache_config"]["enable_prefix_caching"]
    effective["context"] = config["model_config"]["max_model_len"]
    write(root, "settings.json", effective)
    if (
        effective["enable_chunked_prefill"] != engine["chunked"]
        or effective["max_num_batched_tokens"] != engine["budget"]
        or effective["max_num_seqs"] != engine["slots"]
        or effective["prefix_caching"]
        or effective["context"] != CFG["max_model_len"]
    ):
        raise ValueError(f"Unexpected effective settings: {effective}")
    # Warm both HTTP paths and the full prefill length outside measured windows.
    warmups = [("generation", generation(96, 0)), ("completion", body(tokens(8192, -1, 0)))]
    for kind, payload in warmups:
        row = await sample(client, GEN, payload, kind=kind)
        if not row["ok"]:
            raise ValueError(row)
    for _ in range(50):
        if total(await metrics(client), "vllm:request_success_total") == len(warmups):
            break
        await asyncio.sleep(0.2)
    else:
        raise ValueError("Warm-up counters did not settle")

    for repeat in range(CFG["repeats"]):
        cases = [
            ("solo", 0),
            *((condition, n) for n in engine["incumbents"] for condition in ("quiet", "mixed")),
        ]
        if repeat % 2:
            cases.reverse()
        for condition, count in cases:
            await group_run(client, root, count, repeat, condition)
        print(label(engine), f"repeat {repeat + 1} complete", flush=True)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    async with httpx.AsyncClient(timeout=240, trust_env=False) as client:
        if args.case == "calibration":
            for length, capacity in [("short", 1), ("short", 4), ("long", 1)]:
                await run_group(
                    client,
                    args.out,
                    f"calibration-{length}-c{capacity}",
                    "fixed",
                    capacity,
                    CONFIG["prompt_words"][length],
                    0,
                )
        else:
            await run_engine(
                client, args.out, next(e for e in CFG["engines"] if label(e) == args.case)
            )


if __name__ == "__main__":
    asyncio.run(main())
