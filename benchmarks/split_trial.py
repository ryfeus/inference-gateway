"""Cross-host client. All offer, handoff and return times use one monotonic clock."""

import asyncio
import gzip
import json
import sys
import time
import uuid
from pathlib import Path

import httpx
from prefix_cache import body
from prefix_cache_report import total
from split_cases import GROUPS, cases, check_rows, require, seeds


def remote_request(prompt, output, result, verify=False):
    params = result.get("kv_transfer_params") or {}
    require(
        params.get("do_remote_prefill")
        and params.get("remote_block_ids")
        and params.get("remote_engine_id"),
        "Producer returned no KV lease",
    )
    first = result["choices"][0]["token_ids"]
    require(
        len(first) == 1 and result["usage"]["prompt_tokens"] == len(prompt),
        "Invalid producer output",
    )
    # In the label control, have D independently predict token one from transferred blocks.
    suffix = [] if verify else first
    return dict(body(prompt + suffix), max_tokens=output - len(suffix), kv_transfer_params=params)


async def request(client, urls, arm, lane, case, callback):
    prompt = case["prompt"]
    output = case["output"]
    headers = {"X-Request-Id": uuid.uuid4().hex}
    payload = dict(body(prompt), max_tokens=output)
    if arm == "tiers":
        payload["priority"] = case["priority"]
    extra = {}
    if arm == "tuned":
        payload["priority"] = {"chat": -2, "agent": -1, "stream": -1, "long": 2}.get(
            case["kind"], 0
        )
    events = []
    start = time.perf_counter()

    def observe(delta):
        if delta:
            events.append(dict(ms=1000 * (time.perf_counter() - start), ids=delta))
            callback(len(delta))

    if arm in ("split", "fp8"):
        producer = dict(
            payload,
            stream=False,
            max_tokens=1,
            kv_transfer_params=dict(do_remote_decode=True, do_remote_prefill=False),
        )
        del producer["stream_options"]
        resp = await client.post(urls[0] + "/v1/completions", json=producer, headers=headers)
        require(resp.is_success, f"Prefill HTTP {resp.status_code}: {resp.text[:400]}")
        result = resp.json()
        first = result["choices"][0]["token_ids"]
        extra = dict(producer_ms=(time.perf_counter() - start) * 1000, first=first[0])
        verify = case["kind"] == "letter"
        if not verify:
            observe(first)
        payload = remote_request(prompt, output, result, verify)
    done = False
    usage = {}
    async with client.stream(
        "POST", urls[lane] + "/v1/completions", json=payload, headers=headers
    ) as resp:
        if resp.is_error:
            raise ValueError(f"Serve HTTP {resp.status_code}: {(await resp.aread())[:400]!r}")
        async for line in resp.aiter_lines():
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk == "[DONE]":
                done = True
                break
            data = json.loads(chunk)
            require("error" not in data, "Engine stream error")
            usage = data.get("usage") or usage
            for choice in data.get("choices", []):
                observe(choice.get("token_ids"))
    require(
        done
        and usage.get("prompt_tokens") == len(payload["prompt"])
        and usage.get("completion_tokens") == payload["max_tokens"],
        "Incomplete response",
    )
    return dict(
        start_s=start,
        latency_ms=(time.perf_counter() - start) * 1000,
        events=events,
        lane=lane,
        usage=usage,
        **extra,
    )


async def snapshot(client, urls):
    return [(await client.get(url + "/metrics")).raise_for_status().text for url in urls]


async def trial(client, urls, arm, rep, group, root, tok):
    items = list(cases(group, rep, tok))
    split = arm in ("split", "fp8")
    for url in urls:
        (
            await client.post(url + "/reset_prefix_cache", params={"reset_external": "false"})
        ).raise_for_status()
    for prompt in seeds(group, items):
        for url in urls[:1] if split else urls:
            data = dict(body(prompt), stream=False, max_tokens=1)
            del data["stream_options"]
            (await client.post(url + "/v1/completions", json=data)).raise_for_status()
    await asyncio.sleep(0.6)
    before = await snapshot(client, urls)
    results = [None] * len(items)
    load = [0, 0]
    barriers = [asyncio.Event() for r in items if r["kind"] == "stream"]
    epoch = time.perf_counter()

    async def send(i, case):
        count = 0

        def callback(n):
            nonlocal count
            count += n
            if case["kind"] == "stream" and count >= 24:
                barriers[i].set()

        if case["at"]:
            while (lag := epoch + case["at"] - time.perf_counter()) > 0:
                await asyncio.sleep(lag)
        lane = 1 if split else (i % 2 if arm == "balanced" else int(load[0] > load[1]))
        charge = case["size"] + case["output"]
        load[lane] += charge
        try:
            row = await request(client, urls, arm, lane, case, callback)
        finally:
            load[lane] -= charge
        row["start_s"] -= epoch
        if case["kind"] == "letter":
            row["answer"] = tok.decode([row["events"][0]["ids"][0]]).strip()
        results[i] = dict(seq=i, **{k: v for k, v in case.items() if k != "prompt"}, **row)

    release = 0
    samples = []

    async def poll():
        while True:
            pair = await snapshot(client, urls)
            samples.append(
                [
                    time.perf_counter() - epoch,
                    *[
                        [
                            total(m, "vllm:num_requests_running"),
                            total(m, "vllm:num_requests_waiting"),
                            total(m, "vllm:kv_cache_usage_perc"),
                        ]
                        for m in pair
                    ],
                ]
            )
            await asyncio.sleep(0.5)

    async with asyncio.TaskGroup() as tasks:
        monitor = tasks.create_task(poll())
        if group == "quality":
            for i, case in enumerate(items):
                await send(i, case)
        else:
            for i in range(len(barriers)):
                tasks.create_task(send(i, items[i]))
            if barriers:
                async with asyncio.timeout(120):
                    await asyncio.gather(*(b.wait() for b in barriers))
                release = time.perf_counter() - epoch
            rest = [tasks.create_task(send(i, items[i])) for i in range(len(barriers), len(items))]
            if rest:
                await asyncio.gather(*rest)
            while any(r is None for r in results):
                await asyncio.sleep(0.01)
        monitor.cancel()
    seconds = max(r["start_s"] + r["latency_ms"] / 1000 for r in results)
    check_rows(group, rep, results, release)
    target = [len(items)] * 2 if split else [sum(r["lane"] == i for r in results) for i in range(2)]
    for _ in range(60):
        after = await snapshot(client, urls)
        if all(
            (total(b, "vllm:request_success_total") or 0)
            - (total(a, "vllm:request_success_total") or 0)
            == n
            for a, b, n in zip(before, after, target, strict=True)
        ):
            break
        await asyncio.sleep(0.25)
    else:
        raise ValueError("Success counters failed to reconcile")
    data = dict(
        arm=arm,
        repeat=rep,
        group=group,
        release=release,
        seconds=seconds,
        rows=results,
        before=before,
        after=after,
        samples=samples,
    )
    with gzip.open(root / (group + ".json.gz"), "wt") as f:
        json.dump(data, f, allow_nan=False)

    def delta(name, **labels):
        def read(metrics):
            value = total(metrics[1], "vllm:" + name, **labels)
            require(value is not None, f"Missing decoder counter {name} {labels}")
            return value

        return read(after) - read(before)

    if split:
        moved = delta("nixl_bytes_transferred_sum")
        hits = delta("external_prefix_cache_hits_total")
        # v0.35 counts remote blocks in request_prefill_kv_computed_tokens.
        computed = delta("prompt_tokens_by_source_total", source="local_compute")
        remote = delta("prompt_tokens_by_source_total", source="external_kv_transfer")
        print(
            group, "remote bytes", moved, "external tokens", hits, "computed", computed, flush=True
        )
        require(
            moved > 0 and hits > 0 and remote > 0 and 0 <= computed <= 16 * len(items),
            "Missing KV transfer or full decoder prefill",
        )
    print(arm, rep, group, len(items), round(seconds, 3), flush=True)


async def main(host, peer, cell, path):
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained("/model", local_files_only=True)
    urls = [f"http://{ip}:8001" for ip in (host, peer)]
    arm, rep = cell.split("-")
    async with httpx.AsyncClient(timeout=360, trust_env=False) as client:
        for url in urls:
            data = dict(body([1734] * 512), stream=False, max_tokens=2)
            del data["stream_options"]
            (await client.post(url + "/v1/completions", json=data)).raise_for_status()
        # Establish the initial transport before taking timed measurements.
        if arm in ("split", "fp8"):
            await request(
                client,
                urls,
                arm,
                1,
                dict(prompt=[1213] * 512, output=4, kind="probe"),
                lambda _: None,
            )
        await asyncio.sleep(1)
        for group in GROUPS:
            await trial(client, urls, arm, int(rep), group, Path(path), tok)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
