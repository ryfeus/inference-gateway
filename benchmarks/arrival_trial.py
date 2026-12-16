"""Phase 21 follow-up. Replay blocked arrival schedules through two fixed responders."""

import argparse
import asyncio
import gzip
import hashlib
import json
import multiprocessing
import platform
import random
import socket
import time
from contextlib import ExitStack, contextmanager
from importlib.metadata import version
from itertools import permutations
from pathlib import Path

import httpx
import uvicorn
from overhead_cases import Case, digest, require
from overhead_proxy import now
from overhead_trial import fixture, issue, payload, serve, stats

SEEDS = (2111, 2112, 2113)
WIDTH = 24
BLOCKS = 48
SPANS = (0, 25, 100)
ORDERS = tuple(permutations(SPANS))
PATHS = ("direct", "forward")


def design(rep):
    for block in range(BLOCKS):
        for span in ORDERS[(block + rep) % len(ORDERS)]:
            reverse = (block // len(ORDERS) + SPANS.index(span) + rep) % 2
            for path in reversed(PATHS) if reverse else PATHS:
                yield block, span, path


def offers(rep, block, span):
    seed = f"{SEEDS[rep]}/{block}"
    jobs = list(Case(rep, "warm", WIDTH, "direct").jobs())[:WIDTH]
    rng = random.Random("arrival/" + seed)
    times = [rng.random() for _ in jobs]
    low, high = min(times), max(times)
    for j, point in zip(jobs, times, strict=True):
        j["at"] = span * ((point - low) / (high - low))
        # The relay uses the original registry for this wave. Make each block's body unique.
        suffix = random.Random(f"suffix/{seed}/{j['seq']}")
        j["prompt"][-16:] = suffix.choices(range(1000, 19000), k=16)
    return jobs


def body(job):
    return json.dumps(payload(job["prompt"], 8), separators=(",", ":")).encode()


def measured_responder():
    app = fixture()
    records = []

    @app.get("/observations")
    async def observations():
        result = records.copy()
        records.clear()
        return result

    async def measured(scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/v1/completions":
            return await app(scope, receive, send)
        row = {"entered": now()}
        headers = dict(scope["headers"])
        row["key"] = (headers.get(b"x-trial-id") or headers[b"x-request-id"]).decode()
        checksum = hashlib.sha256()
        records.append(row)

        async def read():
            event = await receive()
            if event["type"] == "http.request":
                checksum.update(event["body"])
                if not event.get("more_body", False):
                    row["body"] = checksum.hexdigest()
            return event

        async def write(message):
            if message.get("body") and "first" not in row:
                row["first"] = now()
            await send(message)

        await app(scope, read, write)
        row["end"] = now()

    return measured


def server(listener):
    uvicorn.Server(
        uvicorn.Config(
            measured_responder(),
            loop="asyncio",
            http="h11",
            interface="asgi3",
            log_level="error",
            access_log=False,
            timeout_keep_alive=120,
            timeout_graceful_shutdown=3,
        )
    ).run(sockets=[listener])


@contextmanager
def responder():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        process = multiprocessing.get_context("spawn").Process(target=server, args=(listener,))
        process.start()
        try:
            with httpx.Client(timeout=0.5, trust_env=False) as c:
                for _ in range(100):
                    require(process.is_alive(), "Responder exited")
                    try:
                        c.get(origin + "/observations").raise_for_status()
                        break
                    except httpx.RequestError:
                        time.sleep(0.05)
                else:
                    raise RuntimeError("Responder startup timeout")
            yield origin
        finally:
            process.terminate()
            process.join(6)
            if process.is_alive():
                process.kill()
                process.join()


def validate(data, rep, block, span, path):
    """Check independent clocks, destination and wire bytes before accepting a wave."""
    from overhead_report import audit_trace

    case = Case(rep, "warm", WIDTH, path)
    jobs = offers(rep, block, span)
    require(data["id"] == [rep, block, span, path], "Unexpected wave order")
    records = audit_trace(case, data, jobs)
    require(len(data["responders"]) == 2, "Wrong responder count")
    by_key = {}
    for lane, group in enumerate(data["responders"]):
        for obs in group:
            require(obs["key"] not in by_key, "Duplicate submission")
            by_key[obs["key"]] = (lane, obs)
    require(set(by_key) == {j["key"] for j in jobs}, "Unmatched responder IDs")
    checked = []
    for job, row in zip(jobs, data["rows"], strict=True):
        key = job["key"]
        lane, obs = by_key[key]
        require(
            row["key"] == key
            and row["sha"] == digest(job["prompt"])
            and lane == job["home"]
            and obs["body"] == hashlib.sha256(body(job)).hexdigest(),
            "Mismatched request or responder",
        )
        require(row["at"] == data["start"] + job["at"] / 1000, "Shifted release")
        events = row["events"]
        require(
            row["status"] == 200
            and row["done"]
            and row["usage"] == dict(prompt_tokens=528, completion_tokens=8)
            and [ids for _, ids in events] == [[73]] * 8,
            "Invalid stream",
        )
        stamps = [
            row["at"],
            row["start"],
            obs["entered"],
            obs["first"],
            *[t for t, _ in events],
            row["finish"],
            data["end"],
        ]
        require(
            stamps == sorted(stamps) and obs["first"] <= obs["end"] <= data["end"],
            "Invalid responder clock",
        )
        r = records.get(key)
        if r:
            require(
                r["outcome"] == "200"
                and row["start"] <= r["entered"] <= r["submitted"] <= obs["entered"]
                and obs["first"] <= r["data"] <= events[0][0]
                and r["closed"] <= data["end"],
                "Invalid relay clock",
            )
        checked.append((job, row, obs, r))
    return checked


async def wave(c, control, urls, gateway, rep, block, span, path):
    case = Case(rep, "warm", WIDTH, path)
    jobs = offers(rep, block, span)
    bodies = [body(job) for job in jobs]
    if path == "forward":
        (await control.post(gateway + "/prepare/" + case.name)).raise_for_status()
    start = now() + 0.005
    async with asyncio.TaskGroup() as tasks:
        calls = [
            tasks.create_task(issue(c, urls, gateway, case, j, b, start + j["at"] / 1000))
            for j, b in zip(jobs, bodies, strict=True)
        ]
    trace = await stats(control, gateway, WIDTH) if path == "forward" else {}
    observations = [
        (await control.get(url + "/observations")).raise_for_status().json() for url in urls
    ]
    data = dict(
        id=[rep, block, span, path],
        start=start,
        rows=[t.result() for t in calls],
        trace=trace,
        responders=observations,
        end=now(),
    )
    validate(data, rep, block, span, path)
    return data


async def capture(rep, urls, gateway, output):
    limits = httpx.Limits(max_keepalive_connections=80, keepalive_expiry=120)
    async with (
        httpx.AsyncClient(limits=limits, trust_env=False, timeout=125) as c,
        httpx.AsyncClient(trust_env=False, timeout=10) as control,
    ):
        for path in PATHS:
            await wave(c, control, urls, gateway, rep, -1, 0, path)
        for block, span, path in design(rep):
            data = await wave(c, control, urls, gateway, rep, block, span, path)
            output.write(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n")
            if (block + 1) % 12 == 0 and span == ORDERS[(block + rep) % 6][-1] and path == PATHS[0]:
                print("repeat", rep, "block", block + 1, flush=True)


def run(root):
    root.mkdir(parents=True)
    runtime = {k: version(k) for k in ("uvicorn", "fastapi", "httpx", "starlette", "anyio")}
    runtime.update(system=platform.system(), python=platform.python_version())
    (root / "runtime.json").write_text(json.dumps(runtime) + "\n")
    for rep in range(len(SEEDS)):
        with ExitStack() as stack:
            urls = [stack.enter_context(responder()) for _ in range(2)]
            gateway = stack.enter_context(serve(urls, rep))
            with gzip.open(root / f"waves-{rep}.jsonl.gz", "xt", compresslevel=3) as output:
                asyncio.run(capture(rep, urls, gateway, output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    run(parser.parse_args().capture)
