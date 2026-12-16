"""Serial open-loop FIFO with measured service and per-offer source counters."""

import asyncio
import gzip
import importlib.metadata
import json
import sys
import time
from pathlib import Path

import httpx
from prefix_cache import body
from prefix_cache_report import total
from residency_cases import describe, digest, groups
from trial import GEN, sample

MP = "http://127.0.0.1:8080"
OUT = Path("/out")


async def reset(client, target=None):
    (OUT / "target.json").write_text(json.dumps(target))
    response = await client.post(GEN + "/reset_prefix_cache", params={"reset_external": "false"})
    response.raise_for_status()


async def metrics(client, target=None):
    for _ in range(200):
        text = (await client.get(GEN + "/metrics")).raise_for_status().text
        if target is None or total(text, "vllm:request_success_total") == target:
            return text
        await asyncio.sleep(0.02)
    raise ValueError("Missing completion counter")


async def pin_probe(client, ids):
    schema = (await client.get(MP + "/openapi.json")).raise_for_status().json()
    result = await client.post(
        MP + "/pin", json=dict(tokens=ids, location="LocalCPUBackend", instance_id="phase17a")
    )
    probe = dict(
        routes=sorted(schema["paths"]),
        status=result.status_code,
        response=result.text[:500],
        version=importlib.metadata.version("lmcache"),
    )
    (OUT / "connector.json").write_text(json.dumps(probe))
    if result.status_code not in (404, 405) or any(
        s.endswith(("/pin", "/unpin")) for s in schema["paths"]
    ):
        raise ValueError("Check connector pin semantics before scoring")


async def run(client, arm):
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file("/models/generation/tokenizer.json")
    window = json.loads(Path("experiments/residency-window.json").read_text())
    info = await client.get(GEN + "/server_info", params={"config_format": "json"})
    (OUT / "settings.json").write_text(info.raise_for_status().text)

    def encode(text):
        return tokenizer.encode(text, add_special_tokens=False).ids

    async def request(ids, outputs):
        return await sample(client, GEN, dict(body(ids), max_tokens=outputs), kind="completion")

    async def host():
        return (
            (await client.get(MP + "/metrics")).raise_for_status().text if arm == "lmcache" else ""
        )

    warm = await request([1001] * 288, 4)
    if not warm["ok"]:
        raise ValueError(warm)
    await metrics(client, 1)
    (OUT / "warm.json").write_text(json.dumps(warm))
    if arm == "lmcache":
        await pin_probe(client, [1001] * 256)
    for kind, seed, length, rows in groups(encode, window, arm):
        tag = f"{kind}-{seed}-{length}"
        key = next(r for r in rows if r["role"] == "hot")
        target = dict(
            tag=tag, protect=arm == "hold", length=length, sha=digest(key["ids"][:length])
        )
        if arm == "lmcache":
            await asyncio.sleep(0.3)
            (await client.post(MP + "/cache/clear", json={"force": False})).raise_for_status()
        await reset(client, target)
        meta = [describe(r) for r in rows]
        snapshots = [await metrics(client)]
        l1 = [await host()]
        start_wall, start = time.time(), time.perf_counter()
        for row, item in zip(rows, meta, strict=True):
            await asyncio.sleep(max(0, start + row["at"] - time.perf_counter()))
            item["sent"] = time.perf_counter() - start
            response = await request(row["ids"], row["outputs"])
            item["end"] = time.perf_counter() - start
            item["response"] = response
            if response["ok"]:
                token_ids = [i for event in response["events"] for i in event["ids"]]
                item["first"] = tokenizer.decode(token_ids[:1]).strip()
            count = (total(snapshots[-1], "vllm:request_success_total") or 0) + int(response["ok"])
            snapshots.append(await metrics(client, count))
        if arm == "lmcache":
            await asyncio.sleep(0.3)
        l1.append(await host())
        await reset(client)
        probe = None
        if arm == "hold":
            probe = await request(key["ids"], 1)
            await metrics(client, total(snapshots[-1], "vllm:request_success_total") + 1)
        with gzip.open(OUT / f"{tag}.json.gz", "wt") as f:
            json.dump(
                dict(
                    target=target,
                    rows=meta,
                    start=start_wall,
                    metrics=snapshots,
                    host=l1,
                    probe=probe,
                ),
                f,
                allow_nan=False,
            )
        print(arm, tag, len(rows), round(meta[-1]["end"], 3), flush=True)


async def main():
    async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
        await run(client, sys.argv[1])


if __name__ == "__main__":
    asyncio.run(main())
