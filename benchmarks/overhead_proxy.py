"""Loopback benchmark process. Only accepts the synthetic trace registered at reset."""

import json
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from overhead_cases import cases, digest, route

from inference_lab.admission import Gate, Limit
from inference_lab.main import Call, Forward

now = time.monotonic


class Pass(Gate):
    @asynccontextmanager
    async def enter(self, queue_ms):
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1


class Trace:
    def __init__(self, case, origins):
        self.case = case
        self.origins = origins
        self.loads = [0, 0]
        self.jobs = {}
        self.records = {}
        self.resident = {}
        self.gate = (
            Pass(Limit(100, 0, 0, 120000))
            if case.path == "forward"
            else Gate(Limit(24, 0, 150, 120000) if case.forced else Limit(8, 8, 150, 120000))
        )
        for job in case.jobs():
            self.jobs[job["key"]] = job["home"]
            if job["prime"] is not None:
                self.resident[digest(job["prompt"][:-16])] = {job["prime"]}
        self.cpu = None
        self.last = None

    def report(self):
        return dict(
            records=self.records,
            gate=self.gate.metrics(),
            loads=self.loads,
            cpu_ms=1000 * (self.last - self.cpu) if self.last else 0,
        )

    @property
    def drained(self):
        return not any(self.loads) and all("closed" in r for r in self.records.values())


class Relay(Forward):
    def __init__(self, client, trace, key, body):
        self.trace = trace
        self.row = trace.records[key]
        call = Call("chat", "qwen", "synthetic", key, self.row["entered"], 120000, 150)
        super().__init__(client, "", body, "application/json", call, trace.gate)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.row.update(closed=now(), outcome=self.outcome)
            self.trace.last = time.process_time()

    async def dispatch(self, scope, receive, send):
        self.row["queued"] = now()
        await super().dispatch(scope, receive, send)

    async def forward(self, method, send):
        row, t = self.row, self.trace
        row["acquired"] = now()
        home = t.jobs[self.call.request_id]
        lane = home
        head = None
        if t.case.path in ("track", "route"):
            head = digest(json.loads(self.payload)["prompt"][:-16])
            locations = t.resident.get(head, set())
            row["locations"] = sorted(locations)
            if t.case.path == "route":
                row["suggested"] = route(home, t.loads, locations)
                if not t.case.forced:
                    lane = row["suggested"]
        self.url = t.origins[lane] + "/v1/completions"
        row.update(lane=lane, load=list(t.loads), submitted=now())
        t.loads[lane] += 1

        async def observed(message):
            if message["type"] == "http.response.start":
                row["headers"] = now()
            elif message.get("body") and "data" not in row:
                row["data"] = now()
            await send(message)

        try:
            await super().forward(method, observed)
            if head and self.outcome == "200":
                t.resident.setdefault(head, set()).add(lane)
        finally:
            t.loads[lane] -= 1
            row["released"] = now()


def proxy(origins, rep):
    @asynccontextmanager
    async def lifetime(app):
        async with httpx.AsyncClient(
            timeout=120, trust_env=False, limits=httpx.Limits(max_keepalive_connections=48)
        ) as client:
            app.state.client = client
            yield

    app = FastAPI(lifespan=lifetime)
    allowed = {c.name: c for c in cases(rep) if c.path != "direct"}
    trace = None

    @app.post("/prepare/{name}")
    async def prepare(name: str):
        nonlocal trace
        if name not in allowed or (trace and not trace.drained):
            raise HTTPException(409)
        trace = Trace(allowed[name], origins)
        return True

    @app.get("/stats")
    async def stats():
        if trace is None or not trace.drained:
            raise HTTPException(409)
        return trace.report()

    @app.post("/v1/completions")
    async def stream(request: Request):
        when = now()
        cpu = time.process_time()
        key = request.headers.get("x-trial-id", "")
        raw = await request.body()
        if trace is None or key not in trace.jobs or key in trace.records:
            raise HTTPException(409)
        # The driver sends one frozen payload per synthetic ID. No user-selected origin.
        if trace.cpu is None:
            trace.cpu = cpu
        trace.records[key] = dict(entered=when)
        return Relay(app.state.client, trace, key, raw)

    return app
