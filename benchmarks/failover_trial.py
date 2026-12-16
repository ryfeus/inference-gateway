"""Isolated, single-use failover for synthetic Phase 19 streams only."""

import asyncio
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx
from failover_cases import POLICIES, cases
from prefix_cache_report import total
from route_cases import require
from route_trial import Client, save


@dataclass
class Attempt:
    lane: int
    start: float
    status: int = 0
    proof: str = ""
    guidance: str = ""
    submitted: float | None = None
    committed: float | None = None
    closed: float | None = None
    end: float | None = None
    depth: int = 0
    events: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    complete: bool = False

    def refuse(self, proof, status, guidance=""):
        require(
            self.submitted is None and self.committed is None and not self.proof,
            "Cannot certify a submitted operation",
        )
        require(
            (proof, status)
            in {("saturation", 429), ("429", 429), ("503", 503), ("terminated", 502)},
            "Untrusted refusal",
        )
        self.proof, self.status, self.guidance = proof, status, guidance

    def submit(self, now):
        require(
            not self.proof and self.submitted is None and self.committed is None,
            "Duplicate or refused submission",
        )
        self.submitted = now

    def recoverable(self, offer):
        return (
            offer.safe
            and offer.role == "target"
            and bool(self.proof)
            and self.submitted is None
            and self.committed is None
            and not self.events
        )


class Driver:
    """The caller cancels the task on disconnect. A submitted POST is never replayed."""

    def __init__(self, case, client, urls):
        require(case.policy in POLICIES, "Bad policy")
        self.case, self.client, self.urls = case, client, urls
        self.locks = [asyncio.Lock(), asyncio.Lock()]
        self.pending = [0, 0]
        self.claimed = set()
        self.epoch = asyncio.get_running_loop().time()

    def clock(self):
        return 1000 * (asyncio.get_running_loop().time() - self.epoch)

    async def until(self, ms):
        while (remaining := ms - self.clock()) > 0:
            await asyncio.sleep(remaining / 1000)

    async def stream(self, a, payload, slow):
        a.submit(self.clock())
        try:
            async with self.client.stream(
                "POST", self.urls[a.lane] + "/v1/completions", json=payload
            ) as response:
                if response.status_code != 200:
                    a.status = response.status_code
                    a.guidance = response.headers.get("retry-after", "")
                    return
                if not slow:
                    a.committed = self.clock()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    value = line[5:].strip()
                    if value == "[DONE]":
                        a.complete = True
                        break
                    data = json.loads(value)
                    a.usage = data.get("usage") or a.usage
                    for choice in data.get("choices", []):
                        ids = choice.get("token_ids") or []
                        if ids:
                            a.events.append([self.clock(), ids])
                if not a.complete or not a.usage:
                    raise httpx.RemoteProtocolError("Truncated completion")
                if not slow:
                    a.status = 200
        finally:
            a.closed = self.clock()

    async def attempt(self, offer, a, payload, first):
        fault = self.case.fault if offer.role == "target" and a.lane == 0 else "healthy"
        a.depth = self.pending[a.lane]
        if fault == "terminated":
            # The shell has already stopped the container. Only GET is attempted.
            try:
                await self.client.get(self.urls[0] + "/health")
            except httpx.ConnectError:
                a.refuse("terminated", 502)
                return
            raise ValueError("Stopped replica still reachable")
        if first and fault in ("saturation", "429", "503"):
            if fault == "saturation":
                require(a.depth == self.case.depth and a.depth > 0, "Queue was not full")
            a.refuse(fault, 503 if fault == "503" else 429, "1")
            return
        self.pending[a.lane] += 1
        try:
            async with self.locks[a.lane]:
                await self.stream(a, payload, fault == "slow")
        finally:
            self.pending[a.lane] -= 1
        if fault == "slow" and a.complete:
            # Upstream has drained. Withhold the buffered result until the caller times out.
            await asyncio.Future()

    async def run(self, offer, payload, *, budget_ms=None):
        require(offer.seq not in self.claimed, "Duplicate logical offer")
        self.claimed.add(offer.seq)
        await self.until(offer.at)
        deadline = offer.deadlines[1]
        if budget_ms is not None:
            deadline = min(deadline, offer.at + budget_ms)
        attempts = []
        status = 504
        lane = offer.lane
        try:
            async with asyncio.timeout_at(self.epoch + deadline / 1000):
                for i in range(2):
                    if self.clock() >= deadline:
                        break
                    a = Attempt(lane, self.clock())
                    attempts.append(a)
                    try:
                        await self.attempt(offer, a, payload, i == 0)
                    except httpx.TimeoutException:
                        a.status = 0 if a.committed is not None else 504
                    except (httpx.HTTPError, json.JSONDecodeError):
                        a.status = 0 if a.committed is not None else 502
                    finally:
                        a.end = self.clock()
                    status = a.status
                    if i or not a.recoverable(offer) or self.case.policy == "reject":
                        break
                    if self.case.policy == "wait":
                        retry_at = a.end + 1000 * int(a.guidance or "0") + self.case.jitter
                        if retry_at >= deadline:
                            break
                        await self.until(retry_at)
                    else:
                        lane = 1
                        await asyncio.sleep(0)
        except TimeoutError:
            status = 0 if attempts and attempts[-1].committed is not None else 504
            if attempts and attempts[-1].end is not None and not attempts[-1].proof:
                attempts[-1].status = status
        return dict(
            **asdict(offer),
            status=status,
            finish=self.clock(),
            attempts=[asdict(x) for x in attempts],
        )


async def metrics(lab, dead):
    return [
        "" if dead and i == 0 else (await lab.client.get(u + "/metrics")).raise_for_status().text
        for i, u in enumerate(lab.urls)
    ]


async def group(lab, case):
    prepared = {o.seq: lab.prompt(o.prefix, o.key, 100 + o.seq) for o in case.offers()}
    for h, url in enumerate(lab.urls):
        if h or not case.dead:
            (
                await lab.client.post(
                    url + "/reset_prefix_cache", params={"reset_external": "false"}
                )
            ).raise_for_status()

    async def prime(h):
        return [await lab.request(h, lab.prompt(n, key, 0)) for key, n in case.prime(h)]

    start = asyncio.get_running_loop().time()
    primed = await asyncio.gather(prime(0), prime(1))
    prepare_ms = 1000 * (asyncio.get_running_loop().time() - start)
    require(not any(r["hit"] for lane in primed for r in lane), "Prime was warm")
    await asyncio.sleep(0.25)
    before = await metrics(lab, case.dead)
    driver = Driver(case, lab.client, lab.urls)

    async def serve(o):
        payload, label, sha = prepared[o.seq]
        payload.update(max_tokens=o.outputs, stream=True, stream_options={"include_usage": True})
        row = await driver.run(o, payload)
        return dict(row, sha=sha, label=label)

    async with asyncio.TaskGroup() as tg:
        tasks = [tg.create_task(serve(o)) for o in case.offers()]
    rows = [t.result() for t in tasks]
    require(not any(driver.pending), "Undrained FIFO")
    for _ in range(60):
        after = await metrics(lab, case.dead)
        if all(
            not a
            or total(b, "vllm:request_success_total") - total(a, "vllm:request_success_total")
            == sum(x["lane"] == h and x["complete"] for r in rows for x in r["attempts"])
            for h, (a, b) in enumerate(zip(before, after, strict=True))
        ):
            break
        await asyncio.sleep(0.2)
    else:
        raise ValueError("Counters did not settle")
    save(
        lab.root,
        case.name,
        dict(
            case=asdict(case),
            primed=primed,
            prepare_ms=prepare_ms,
            rows=rows,
            before=before,
            after=after,
        ),
    )
    print(case.name, len(rows), "offers", round(max(r["finish"] for r in rows)), "ms", flush=True)


async def main(trial, peer, tag, root, mode="live"):
    from tokenizers import Tokenizer

    require(mode in ("live", "terminated"), "Unknown mode")
    urls = [f"http://{ip}:8001" for ip in (trial, peer)]
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        lab = Client(client, urls, Path(root), Tokenizer.from_file("/model/tokenizer.json"))
        if mode == "live":
            for h in range(2):
                await lab.request(h, lab.prompt(1024, 90000 + h, 0))
        for case in cases(tag, mode == "terminated"):
            await group(lab, case)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
