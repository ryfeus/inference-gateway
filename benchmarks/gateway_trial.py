"""Paired direct and proxied trials. Release each wave together, then drain it."""

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx
from decision_cases import CODES, completion_prompt, fingerprint
from decision_trial import validate
from dispatch_cases import WORKLOADS, offers

PORTS = {"native": 8002, "state": 8000, "chat": 8001}
WIDTHS = (1, 4, 24)
ORDERS = (("direct", "gateway"), ("gateway", "direct"))
PROXY = "http://127.0.0.1:8080"


def cases():
    return [
        event
        for group in WORKLOADS
        for event in offers(group)
        if event["phase"] == "low" and event["kind"] != "cold"
    ]


def prepare(engine, case, handles):
    payload = dict(state=case["state"], questions={"action": case["question"]})
    if engine == "native":
        return "/v1/systemone", payload
    if engine == "state":
        return f"/states/{handles[case['state']]}/decisions", dict(
            questions=payload["questions"],
            priority=int(case["kind"] != "urgent"),
            batching="bucket",
        )
    text = (
        completion_prompt(payload)
        .removeprefix("<|im_start|>user\n")
        .removesuffix("<|im_end|>\n<|im_start|>assistant\n")
    )
    return "/v1/chat/completions", dict(
        model="qwen",
        messages=[dict(role="user", content=text)],
        max_tokens=8,
        temperature=0,
        stream=True,
    )


async def read_chat(response, row, keys, start):
    content = ""
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            row["done"] = True
            break
        delta = json.loads(data)["choices"][0]["delta"].get("content")
        if delta:
            if not content:
                row["ttft_ms"] = (time.perf_counter() - start) * 1000
            content += delta
    code = content.strip()
    row["choice"] = dict(zip(CODES, keys, strict=False)).get(code)
    row["output"] = fingerprint(content)


async def issue(client, engine, prepared, start):
    case, path, payload = prepared
    keys = list(case["question"]["criteria"])
    row = dict(
        name=case["name"],
        digest=case["digest"],
        request=fingerprint(payload),
        deadline_ms=case["deadline"],
        done=False,
        choice=None,
    )
    async with client.stream("POST", path, json=payload) as response:
        row["status"] = response.status_code
        if response.status_code != 200:
            await response.aread()
            row["retry_after"] = response.headers.get("retry-after")
        elif engine == "chat":
            await read_chat(response, row, keys, start)
        else:
            answer = json.loads(await response.aread())["answers"]["action"]
            row["choice"] = answer["choice"]
            row["probabilities"] = validate(row["choice"], answer["probabilities"], keys)
            row["done"] = True
    row["ms"] = (time.perf_counter() - start) * 1000
    row["correct"] = row["done"] and row["choice"] in case["acceptable"]
    return row


async def trial(client, engine, samples, width):
    handles = {}
    cold = []
    if engine == "state":
        for state in dict.fromkeys(c["state"] for c in samples):
            start = time.perf_counter()
            result = await client.post("/states", json={"state": state, "tier": "gpu"})
            ms = (time.perf_counter() - start) * 1000
            body = result.raise_for_status().json()
            if body["status"] != "encoded":
                raise ValueError("Registration was not cold")
            handles[state] = body["state_id"]
            cold.append(dict(state=fingerprint(state), ms=ms))
    prepared = [(case, *prepare(engine, case, handles)) for case in samples]
    rows = []
    begin = time.perf_counter()
    for i in range(0, len(prepared), width):
        start = time.perf_counter()
        rows.extend(
            await asyncio.gather(
                *(issue(client, engine, item, start) for item in prepared[i : i + width])
            )
        )
    elapsed = time.perf_counter() - begin
    deleted = []
    for handle in handles.values():
        start = time.perf_counter()
        response = await client.delete(f"/states/{handle}")
        deleted.append((time.perf_counter() - start) * 1000)
        if not response.raise_for_status().json()["released"]:
            raise ValueError("Handle not released")
    return dict(rows=rows, seconds=elapsed, cold=cold, delete_ms=deleted)


async def run(engine, directory):
    samples = cases()
    async with (
        httpx.AsyncClient(base_url=PROXY, timeout=150, trust_env=False) as proxy,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{PORTS[engine]}", timeout=150, trust_env=False
        ) as direct,
    ):
        clients = {"direct": direct, "gateway": proxy}
        with (directory / f"{engine}.jsonl").open("x") as f:
            for route, client in clients.items():
                warmup = await trial(client, engine, samples[:2], 1)
                if not all(r["done"] for r in warmup["rows"]):
                    raise ValueError("Warmup failed")
                print(json.dumps(dict(warmup=route, **warmup)), file=f, flush=True)
            for width in WIDTHS:
                for repeat, order in enumerate(ORDERS):
                    for route in order:
                        result = await trial(clients[route], engine, samples, width)
                        metrics = (await proxy.get("/metrics")).raise_for_status().json()
                        if engine == "state":
                            health = (await direct.get("/health")).raise_for_status().json()
                            result["cache"] = health["cache"]
                        print(
                            json.dumps(
                                dict(
                                    engine=engine,
                                    route=route,
                                    width=width,
                                    repeat=repeat,
                                    metrics=metrics,
                                    **result,
                                )
                            ),
                            file=f,
                            flush=True,
                        )
                        print(engine, route, width, repeat, round(result["seconds"], 3), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("engine", choices=list(PORTS))
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    asyncio.run(run(args.engine, args.directory))
