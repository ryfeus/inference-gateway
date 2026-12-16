"""Phase 26. Reuse the original payloads, release barrier and admission loop."""

import argparse
import asyncio
import hashlib
import json
import time
from pathlib import Path

import httpx
import overload
import prefill_contention as prefill
import scheduling
from prefix_cache import body, settled_snapshot, tokens
from prefix_cache_report import CFG as CACHE
from prefix_cache_report import stage_metrics
from trial import GEN, sample, write

SPEC = json.loads(Path("experiments/scale.json").read_text())
CAP = 49152
BLOCK = SPEC["block_size"]
BUDGETS = {str(b): b for b in SPEC["budgets"]}
REPEATS = range(3)


def require(test, reason):
    if not test:
        raise ValueError(reason)


def layout(blocks, incumbent=112):
    require(type(blocks) is int and blocks > 1, "Missing GPU blocks")
    k = (blocks - 1) * BLOCK
    incoming = prefill.CFG["burst_prefix_tokens"]
    room = k - 4 * (incumbent + prefill.CFG["incumbent_output_tokens"])
    while incoming and 4 * (incoming + CACHE["suffix_tokens"] + CACHE["output_tokens"]) > room:
        incoming //= 2
    lengths = [
        n
        for n in CACHE["prefix_tokens"]
        if n + CACHE["suffix_tokens"] + CACHE["output_tokens"] <= k
    ]
    require(k >= 18432 and incoming > 0 and lengths, "Insufficient memory for the fixed workload")
    return dict(
        blocks=blocks,
        slots=k,
        allocation=blocks * BLOCK * SPEC["bytes_per_token"],
        burst=incoming,
        lengths=lengths,
        cache_context=min(CACHE["max_model_len"], k),
        scaled=CAP * k // (SPEC["baseline_slots"] * BLOCK) * BLOCK,
    )


def order(rep):
    require(rep in REPEATS, "Unexpected repeat")
    arms = SPEC["policies"]
    return arms[rep:] + arms[:rep]


def settings(info, arm, baseline=None):
    require(arm in (*BUDGETS, *SPEC["cache_modes"], "ramp"), "Unexpected engine")
    model, cache, scheduler = (info[k + "_config"] for k in ("model", "cache", "scheduler"))
    frozen = layout(cache["num_gpu_blocks"])
    if baseline is None:
        require(arm == "16384", "Missing capacity calibration")
    else:
        require(
            frozen == baseline and cache["kv_cache_memory_bytes"] == frozen["allocation"],
            "GPU allocation changed",
        )
    context = 8448 if arm in BUDGETS else 18432 if arm == "ramp" else frozen["cache_context"]
    require(
        model["dtype"] == "torch.bfloat16"
        and model["enforce_eager"]
        and model["max_model_len"] == context
        and model["quantization"] == "fp8"
        and cache["block_size"] == BLOCK
        and cache["enable_prefix_caching"] == (arm in ("native", "lmcache", "ramp"))
        and scheduler["max_num_seqs"] == 8
        and scheduler["policy"] == "fcfs"
        and scheduler["max_num_batched_tokens"] == BUDGETS.get(arm, 2048)
        and scheduler["enable_chunked_prefill"] == (arm != "16384"),
        "Unexpected effective model, cache or scheduler",
    )
    if arm == "ramp":
        ob = info["observability_config"]
        require(
            ob["kv_cache_metrics"]
            and ob["kv_cache_metrics_sample"] == 1
            and ob["enable_logging_iteration_details"],
            "Missing ramp telemetry",
        )
    return frozen


async def host_metrics(client, mode):
    if mode != "lmcache":
        return ""
    result = await client.get("http://127.0.0.1:8080/metrics")
    result.raise_for_status()
    return "\n" + result.text


async def serial(client, folder, mode, length, rep, stage):
    folder.mkdir()
    ids = tokens(length, rep, 0 if stage == "prime" else 1)
    before = await prefill.metrics(client) + await host_metrics(client, mode)
    (folder / "before.prom").write_text(before)
    row = await sample(client, GEN, body(ids), kind="completion", on_tokens=lambda _: None)
    row["input_sha256"] = hashlib.sha256(json.dumps(ids).encode()).hexdigest()
    write(folder, "request.json", row)
    require(
        row["ok"]
        and row["usage"]["prompt_tokens"] == len(ids)
        and row["usage"]["completion_tokens"] == CACHE["output_tokens"]
        and sum(len(e["ids"]) for e in row["events"]) == CACHE["output_tokens"],
        "Invalid cache stream",
    )
    after = await settled_snapshot(client, "native", before, 1, folder.name)
    # Let the MP server publish transfer counters outside measured latency.
    if mode == "lmcache":
        await asyncio.sleep(1)
    after += await host_metrics(client, mode)
    (folder / "after.prom").write_text(after)
    write(folder, "counters.json", stage_metrics(before, after, [row]))


async def cache_trial(client, dest, mode, frozen):
    # Exercise one transfer before measuring deltas, including first-use counters.
    for rep, lengths in [(-1, [256]), *((r, frozen["lengths"]) for r in REPEATS)]:
        for n in lengths:
            root = dest / f"{rep}-{n}"
            root.mkdir()
            await serial(client, root / "prime", mode, n, rep, "prime")
            if mode == "lmcache":
                await scheduling.reset(client)
            await serial(client, root / "return", mode, n, rep, "return")
            print(mode, rep, n, "complete", flush=True)


async def run(root, arm, group=None):
    dest = root / arm
    frozen_path = root / "capacity.json"
    frozen = None if arm == "16384" else json.loads(frozen_path.read_bytes())
    async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10), trust_env=False) as client:
        response = await client.get(GEN + "/server_info", params={"config_format": "json"})
        response.raise_for_status()
        info = response.json()["vllm_config"]
        current = settings(info, arm, frozen)
        if arm == "16384":
            with frozen_path.open("x") as file:
                json.dump(current, file)
            print("Frozen capacity", current, flush=True)
        if arm in BUDGETS:
            budget = BUDGETS[arm]
            engine = next(
                e for e in prefill.CFG["engines"] if e["slots"] == 8 and e["budget"] == budget
            )
            prefill.CFG["burst_prefix_tokens"] = current["burst"]
            await prefill.run_engine(client, dest, engine)
        elif arm in SPEC["cache_modes"]:
            await cache_trial(client, dest, arm, current)
        else:
            rep, policy = group.split("-")
            rep = int(rep)
            require(policy in order(rep), "Unexpected ramp")
            folder = dest / group
            folder.mkdir()
            limit = {"unbounded": None, "original": CAP, "scaled": current["scaled"]}[policy]
            if limit is not None:
                overload.CFG["outstanding_token_limit"] = limit
            write(folder, "admission.json", dict(repeat=rep, policy=policy, limit=limit))
            await overload.run(
                client, folder, "unbounded" if limit is None else "token-budget", rep
            )
    print(arm, group or "", "complete", time.time(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=(*BUDGETS, *SPEC["cache_modes"], "ramp"))
    parser.add_argument("group", nargs="?")
    args = parser.parse_args()
    asyncio.run(run(Path("/out"), args.arm, args.group))
