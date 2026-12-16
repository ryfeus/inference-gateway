"""Phase 21 streaming trials. Local fixed responders or two isolated vLLM replicas."""

import asyncio
import gzip
import json
import multiprocessing
import platform
import socket
import sys
import time
from contextlib import ExitStack, contextmanager
from importlib.metadata import version
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request
from overhead_cases import Case, cases, digest, require
from overhead_proxy import now, proxy
from starlette.responses import StreamingResponse


def fixture():
    app = FastAPI()

    @app.post("/v1/completions")
    async def fixed(req: Request):
        data = await req.json()
        n = data["max_tokens"]
        usage = dict(prompt_tokens=len(data["prompt"]), completion_tokens=n)

        async def stream():
            await asyncio.sleep(0.012 if n == 8 else 0.08)
            for _ in range(n):
                yield b'data: {"choices":[{"token_ids":[73]}]}\n\n'
                await asyncio.sleep(0.001 if n == 8 else 0.005)
            yield ("data: " + json.dumps(dict(usage=usage)) + "\n\ndata: [DONE]\n\n").encode()

        return StreamingResponse(stream(), media_type="text/event-stream")

    return app


def run_server(listener, origins, rep):
    app = proxy(origins, rep) if origins else fixture()
    config = uvicorn.Config(
        app,
        log_level="error",
        access_log=False,
        loop="asyncio",
        http="h11",
        timeout_keep_alive=120,
        timeout_graceful_shutdown=3,
    )
    uvicorn.Server(config).run(sockets=[listener])


@contextmanager
def serve(origins=None, rep=0):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        process = multiprocessing.get_context("spawn").Process(
            target=run_server, args=(listener, origins, rep)
        )
        process.start()
        try:
            with httpx.Client(timeout=0.5, trust_env=False) as c:
                for _ in range(60):
                    require(process.is_alive(), "Loopback process exited")
                    try:
                        if c.get(url + "/health").status_code == 404:
                            break
                    except httpx.RequestError:
                        time.sleep(0.05)
                else:
                    raise RuntimeError("Loopback server startup failed")
            yield url
        finally:
            process.terminate()
            process.join(6)
            if process.is_alive():
                process.kill()
                process.join()


def payload(prompt, n):
    return dict(
        model="qwen",
        prompt=prompt,
        add_special_tokens=False,
        temperature=0,
        max_tokens=n,
        ignore_eos=True,
        stream=True,
        stream_options=dict(include_usage=True),
        return_token_ids=True,
    )


async def metrics(c, origins):
    return [(await c.get(url + "/metrics")).raise_for_status().text for url in origins]


async def prime(c, origins, jobs):
    for url in origins:
        (
            await c.post(url + "/reset_prefix_cache", params={"reset_external": "false"})
        ).raise_for_status()

    async def lane(h):
        total = 0
        for job in jobs:
            if job["prime"] != h:
                continue
            prompt = job["prompt"][:-16] + [26119] * 16
            body = payload(prompt, 1)
            del body["stream_options"]
            body["stream"] = False
            result = (
                (await c.post(origins[h] + "/v1/completions", json=body)).raise_for_status().json()
            )
            usage = result["usage"]
            require(
                usage["prompt_tokens"] == len(prompt)
                and usage["completion_tokens"] == 1
                and not usage["prompt_tokens_details"]["cached_tokens"],
                "Prime mismatch",
            )
            total += len(prompt)
        return total

    return await asyncio.gather(lane(0), lane(1))


def counter(text, name):
    return sum(
        float(line.rsplit(" ", 1)[1])
        for line in text.splitlines()
        if line.startswith("vllm:" + name + "{") or line.startswith("vllm:" + name + " ")
    )


async def settle(c, origins, before, expected):
    for _ in range(240):
        after = await metrics(c, origins)
        if all(
            counter(b, "request_success_total") - counter(a, "request_success_total") >= n
            and not counter(b, "num_requests_running")
            and not counter(b, "num_requests_waiting")
            for a, b, n in zip(before, after, expected, strict=True)
        ):
            return after
        await asyncio.sleep(0.05)
    raise ValueError("Backend failed to drain")


async def issue(c, urls, gateway, case, job, body, at):
    url = urls[job["home"]] if case.path == "direct" else gateway
    while (left := at - now()) > 0:
        await asyncio.sleep(left)
    headers = {
        "x-trial-id": job["key"],
        "content-type": "application/json",
        "accept-encoding": "identity",
    }
    events = []
    usage = None
    done = False
    start = now()
    async with c.stream("POST", url + "/v1/completions", content=body, headers=headers) as resp:
        status = resp.status_code
        if status == 200:
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                require(not done, "Unexpected data after completion")
                if raw == "[DONE]":
                    done = True
                    continue
                obj = json.loads(raw)
                require("error" not in obj, "Upstream stream failure")
                usage = obj.get("usage") or usage
                for item in obj.get("choices", []):
                    if tokens := item.get("token_ids"):
                        events.append([now(), tokens])
                if case.mode == "cancel" and events:
                    break
        else:
            await resp.aread()
            require(case.mode == "active" and status in (429, 504), "Unexpected HTTP error")
            if status == 429:
                require(resp.headers.get("retry-after") == "1", "Missing retry guidance")
    finish = now()
    if case.mode == "cancel":
        require(events and not done, "Disconnect missed its boundary")
    elif status == 200:
        require(
            done
            and usage
            and usage["prompt_tokens"] == len(job["prompt"])
            and sum(len(t) for _, t in events) == usage["completion_tokens"] == case.output,
            "Truncated stream",
        )
    return dict(
        key=job["key"],
        sha=digest(job["prompt"]),
        at=at,
        start=start,
        finish=finish,
        status=status,
        events=events,
        usage=usage,
        done=done,
    )


async def stats(c, gateway, n):
    for _ in range(200):
        resp = await c.get(gateway + "/stats")
        if resp.status_code == 200:
            data = resp.json()
            if len(data["records"]) == n:
                require(
                    data["loads"] == [0, 0]
                    and not data["gate"]["active"]
                    and not data["gate"]["waiting"],
                    "Leaked slot",
                )
                return data
        await asyncio.sleep(0.01)
    raise ValueError("Gateway failed to drain")


async def group(c, urls, gateway, case, live):
    jobs = list(case.jobs())
    bodies = [
        json.dumps(payload(j["prompt"], j["output"]), separators=(",", ":")).encode() for j in jobs
    ]
    prep = now()
    primed = await prime(c, urls, jobs) if live else [0, 0]
    prime_ms = (now() - prep) * 1000
    if case.path != "direct":
        (await c.post(gateway + "/prepare/" + case.name)).raise_for_status()
    before = await metrics(c, urls) if live else []
    start = now()
    rows = []
    for i in range(0, len(jobs), case.width):
        at = start + jobs[i]["at"] / 1000 if case.mode == "active" else now()
        async with asyncio.TaskGroup() as tasks:
            wave = [
                tasks.create_task(issue(c, urls, gateway, case, j, bodies[j["seq"]], at))
                for j in jobs[i : i + case.width]
            ]
            if case.mode == "active":
                # Release both waves against one clock, even while wave one is running.
                wave.extend(
                    tasks.create_task(
                        issue(c, urls, gateway, case, j, bodies[j["seq"]], start + j["at"] / 1000)
                    )
                    for j in jobs[case.width :]
                )
        rows.extend(t.result() for t in wave)
        if case.mode == "active":
            break
        if case.mode == "cancel" and case.path != "direct":
            await stats(c, gateway, len(rows))
    trace = {} if case.path == "direct" else await stats(c, gateway, len(jobs))
    expected = [0, 0]
    for j, r in zip(jobs, rows, strict=True):
        if r["done"]:
            h = j["home"] if not trace else trace["records"][j["key"]]["lane"]
            expected[h] += 1
    if case.mode == "cancel" and live:
        await asyncio.sleep(0.75)
    after = await settle(c, urls, before, expected) if live else []
    return dict(
        case=vars(case),
        live=live,
        rows=rows,
        trace=trace,
        primed=primed,
        prime_ms=prime_ms,
        start=start,
        before=before,
        after=after,
        observed_end=now(),
    )


async def run(urls, gateway, root, rep, live):
    async with httpx.AsyncClient(
        timeout=125,
        trust_env=False,
        limits=httpx.Limits(max_keepalive_connections=80, keepalive_expiry=120),
    ) as c:
        # Two short warm-up probes per origin, one direct and one through the relay.
        warm = Case(rep, "cold", 1, "forward")
        (await c.post(gateway + "/prepare/" + warm.name)).raise_for_status()
        for path in ("direct", "forward"):
            case = Case(rep, "cold", 1, path)
            for j in list(case.jobs())[:2]:
                j["prompt"] = [1717 if path == "direct" else 1718] * 128
                body = json.dumps(payload(j["prompt"], 8)).encode()
                await issue(c, urls, gateway, case, j, body, now())
        await stats(c, gateway, 2)
        await asyncio.sleep(0.5)
        for case in cases(rep):
            data = await group(c, urls, gateway, case, live)
            with gzip.open(root / (case.name + ".json.gz"), "wt") as f:
                json.dump(data, f, allow_nan=False)
            print(
                case.name,
                len(data["rows"]),
                round(data["observed_end"] - data["start"], 3),
                flush=True,
            )
        if live:
            for url in urls:
                resp = await c.post(url + "/v1/completions", json=payload([1919] * 128, 4))
                require(resp.is_success and "[DONE]" in resp.text, "End probe failed")


def trial(rep, root, origins=None):
    environment = {p: version(p) for p in ("uvicorn", "httpx", "fastapi", "anyio", "starlette")}
    environment.update(python=platform.python_version(), system=platform.system())
    (root / "runtime.json").write_text(json.dumps(environment) + "\n")
    with ExitStack() as stack:
        urls = origins or [stack.enter_context(serve()) for _ in range(2)]
        gateway = stack.enter_context(serve(urls, rep))
        asyncio.run(run(urls, gateway, root, rep, origins is not None))


if __name__ == "__main__":
    if len(sys.argv) == 2:
        for i in range(3):
            root = Path(sys.argv[1]) / f"overhead-{i}"
            root.mkdir(parents=True)
            trial(i, root)
    else:
        first, second, tag, folder = sys.argv[1:]
        trial(int(tag.split("-")[1]), Path(folder), [f"http://{h}:8001" for h in (first, second)])
