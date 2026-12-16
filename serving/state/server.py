"""Loopback-only Phase 8 text-decision API."""

import argparse
import asyncio
import os
from contextlib import asynccontextmanager
from typing import Literal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from registry import Fault, Registry
from scheduler import Scheduler


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Registration(Payload):
    state: str = Field(max_length=262144)
    tier: Literal["gpu", "cpu"] = "gpu"
    priority: int = Field(default=1, ge=0, le=3)


class Questions(Payload):
    questions: dict = Field(min_length=1, max_length=32)
    priority: int = Field(default=1, ge=0, le=3)
    deadline_ms: float | None = Field(default=None, ge=0, le=300000, allow_inf_nan=False)
    caller_timeout_ms: float | None = Field(default=None, ge=0, le=300000, allow_inf_nan=False)
    batching: Literal["single", "same", "mixed", "bucket"] = "same"


class Reference(Payload):
    state: str = Field(max_length=262144)
    questions: dict = Field(min_length=1, max_length=32)
    reuse: bool = True


async def connected(request, operation):
    """Stop waiting on a disconnected client, leaving active GPU work leased."""
    task = asyncio.create_task(operation)
    try:
        while not task.done():
            done, _ = await asyncio.wait([task], timeout=0.01)
            if not done and await request.is_disconnected():
                raise Fault(499, "Caller disconnected")
        return await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def partition(request):
    # The backend socket is private to trusted loopback clients.
    return request.headers.get("x-lab-partition", "direct")


def create_app(scheduler):
    @asynccontextmanager
    async def life(app):
        task = asyncio.create_task(scheduler.run())
        try:
            yield
        finally:
            scheduler.stopping = True
            scheduler.wake.set()
            await task

    app = FastAPI(lifespan=life)
    registry = scheduler.registry

    @app.exception_handler(Fault)
    async def fault(request: Request, exc: Fault):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    @app.exception_handler(ValueError)
    async def invalid(request: Request, exc: ValueError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/health")
    async def health():
        return dict(
            policy=scheduler.policy,
            active=scheduler.active,
            queue=len(scheduler.pending),
            namespace=registry.namespace,
            cache=registry.snapshot(),
            device_bytes=scheduler.backend.memory(),
            worker=dict(scheduler.counts),
        )

    @app.post("/states")
    async def register(request: Request, body: Registration):
        return await connected(
            request,
            scheduler.register(body.state, body.tier, body.priority, partition=partition(request)),
        )

    @app.post("/states/{handle}/decisions")
    async def decisions(request: Request, handle: str, body: Questions):
        timeout = None if body.deadline_ms is None else body.deadline_ms / 1000
        caller = None if body.caller_timeout_ms is None else body.caller_timeout_ms / 1000
        return await connected(
            request,
            scheduler.decisions(
                handle,
                body.questions,
                body.priority,
                timeout,
                body.batching,
                caller,
                partition=partition(request),
            ),
        )

    @app.delete("/states/{handle}")
    async def delete(request: Request, handle: str):
        registry.retire(registry.get(handle, partition(request)), "deletions")
        return {"released": True}

    @app.post("/reference")
    async def reference(body: Reference):
        payload = {"state": body.state, "questions": body.questions}
        return await scheduler.enqueue("reference", (payload, body.reuse))

    return app


if __name__ == "__main__":
    from backend import Backend

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--policy", choices=("fifo", "cache-aware", "deadline"), default="fifo")
    cli.add_argument("--max-mib", type=int, default=1536)
    cli.add_argument("--slots", type=int, default=16)
    cli.add_argument("--ttl", type=float, default=900)
    cli.add_argument("--cpu-mib", type=int)
    cli.add_argument("--copy-mib", type=int, default=512)
    cli.add_argument("--max-queue", type=int, default=256)
    cli.add_argument("--work-ms", type=float)
    cli.add_argument("--reserve", type=int, default=0)
    cli.add_argument("--window-ms", type=float, default=4)
    cli.add_argument("--adaptive", action="store_true")
    args = cli.parse_args()
    if min(args.max_mib, args.slots, args.ttl) <= 0 or (
        args.cpu_mib is not None and args.cpu_mib <= 0
    ):
        cli.error("Capacity and TTL must be positive")
    backend = Backend("/models/decision", os.environ["DEC_REV"], "loopback-lab")
    registry = Registry(
        backend.namespace,
        args.max_mib * 1024**2,
        args.slots,
        args.ttl,
        cpu_limit=None if args.cpu_mib is None else args.cpu_mib * 2**20,
    )
    uvicorn.run(
        create_app(
            Scheduler(
                backend,
                registry,
                args.policy,
                window=args.window_ms / 1000,
                max_queue=args.max_queue,
                work_ms=args.work_ms,
                reserve=args.reserve,
                copy_limit=args.copy_mib * 2**20,
                adaptive=args.adaptive,
            )
        ),
        host="127.0.0.1",
        port=8000,
        access_log=False,
    )
