"""Loopback research gateway for streaming chat, native decisions and state handles."""

import asyncio
import json
import math
import os
import re
import secrets
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass

import anyio
import httpx
from fastapi import FastAPI, Request
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from inference_lab.admission import DEFAULTS, Full, Gate, Limit, QueueTimeout

SAFE_HEADERS = {
    b"content-type",
    b"content-encoding",
    b"retry-after",
    b"cache-control",
    b"x-request-id",
}


@dataclass(frozen=True)
class Call:
    operation: str
    model: str
    partition: str
    request_id: str
    started: float
    timeout_ms: float
    queue_ms: float


def budget(request: Request, name: str, maximum: float) -> float:
    supplied = request.headers.get(name)
    if supplied is None:
        return maximum
    value = float(supplied)
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid budget")
    return min(maximum, value)


def failure(status: int, detail: str, request_id: str) -> JSONResponse:
    headers = {"x-gateway-request-id": request_id}
    if status in (429, 503):
        headers["retry-after"] = "1"
    return JSONResponse({"detail": detail}, status, headers=headers)


class Forward(Response):
    """Hold admission while waiting for headers, forwarding SSE and closing upstream."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        url: str,
        body: bytes,
        content_type: str,
        call: Call,
        gate: Gate,
    ):
        super().__init__()
        self.client = client
        self.url = url
        self.payload = body
        self.content_type = content_type
        self.call = call
        self.gate = gate
        self.sent = False
        self.outcome = "cancelled"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async with anyio.create_task_group() as tasks:

            async def disconnect() -> None:
                while (await receive())["type"] != "http.disconnect":
                    pass
                tasks.cancel_scope.cancel()

            tasks.start_soon(disconnect)
            try:
                await self.dispatch(scope, receive, send)
            finally:
                tasks.cancel_scope.cancel()
                self.gate.outcomes[self.outcome] += 1
                self.gate.elapsed_ms += (time.monotonic() - self.call.started) * 1000

    async def dispatch(self, scope: Scope, receive: Receive, send: Send) -> None:
        remaining = self.call.timeout_ms / 1000 - (time.monotonic() - self.call.started)
        try:
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                async with self.gate.enter(self.call.queue_ms):
                    await self.forward(scope["method"], send)
            return
        except Full:
            self.outcome = "full"
            response = failure(429, "Gateway capacity exhausted", self.call.request_id)
        except QueueTimeout:
            self.outcome = "queue_timeout"
            response = failure(504, "Gateway queue deadline expired", self.call.request_id)
        except (TimeoutError, httpx.TimeoutException):
            self.outcome = "timeout"
            response = failure(504, "Gateway completion deadline expired", self.call.request_id)
        except httpx.RequestError:
            self.outcome = "upstream_error"
            response = failure(502, "Upstream unavailable", self.call.request_id)
        if self.sent:
            # Headers are committed. An incomplete SSE stream has no completion event.
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        else:
            await response(scope, receive, send)

    async def forward(self, method: str, send: Send) -> None:
        call = self.call
        headers = {
            "content-type": self.content_type,
            "accept-encoding": "identity",
            "x-request-id": call.request_id,
            "x-lab-operation": call.operation,
            "x-lab-model": call.model,
            "x-lab-priority": "urgent" if call.operation == "urgent" else "regular",
            "x-lab-remaining-ms": str(
                max(0, call.timeout_ms - (time.monotonic() - call.started) * 1000)
            ),
        }
        if call.operation in ("register", "query", "urgent", "delete"):
            headers["x-lab-partition"] = call.partition
        request = self.client.build_request(method, self.url, content=self.payload, headers=headers)
        request.headers.pop("cookie", None)
        upstream = await self.client.send(request, stream=True)
        try:
            outgoing = [
                (k.lower(), v) for k, v in upstream.headers.raw if k.lower() in SAFE_HEADERS
            ]
            outgoing.append((b"x-gateway-request-id", call.request_id.encode()))
            if upstream.status_code in (429, 503) and "retry-after" not in upstream.headers:
                outgoing.append((b"retry-after", b"1"))
            await send(
                {"type": "http.response.start", "status": upstream.status_code, "headers": outgoing}
            )
            self.sent = True
            async for chunk in upstream.aiter_raw():
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            self.outcome = str(upstream.status_code)
        finally:
            with anyio.CancelScope(shield=True):
                await upstream.aclose()


def create_app(
    generative: str,
    decision: str,
    state: str | None = None,
    *,
    owners: Mapping[str, str] | None = None,
    limits: Mapping[str, Limit] | None = None,
    generation_model: str = "generation",
    decision_model: str = "decision",
    max_body: int = 4 * 1024**2,
) -> FastAPI:
    """Each credential maps to a trusted owner, with a fresh random partition per process."""
    config = DEFAULTS | dict(limits or {})
    if config.keys() != DEFAULTS.keys() or max_body <= 0:
        raise ValueError("Invalid gateway limits")
    if owners is not None and (
        not owners
        or any(
            not isinstance(k, str) or not k or not isinstance(v, str) or not v
            for k, v in owners.items()
        )
    ):
        raise ValueError("Invalid owner mapping")
    partitions = {name: secrets.token_hex(24) for name in (owners or {}).values()}
    credentials = {"Bearer " + key: partitions[name] for key, name in (owners or {}).items()}
    local = secrets.token_hex(24)
    gates = {name: Gate(limit) for name, limit in config.items()}
    readers = asyncio.Semaphore(sum(limit.active + limit.waiting for limit in config.values()))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(120, connect=5),
            trust_env=False,
            limits=httpx.Limits(max_connections=sum(limit.active for limit in config.values())),
        ) as client:
            app.state.client = client
            yield

    app = FastAPI(lifespan=lifespan)

    @app.get("/metrics")
    async def metrics() -> dict[str, dict[str, object]]:
        return {name: g.metrics() for name, g in gates.items()}

    async def proxy(request: Request, operation: str, url: str, model: str) -> Response:
        started = time.monotonic()
        request_id = secrets.token_hex(16)
        partition = (
            credentials.get(request.headers.get("authorization", "")) if credentials else local
        )
        if partition is None:
            return failure(401, "Unauthorized", request_id)
        gate = gates[operation]
        if readers.locked():
            gate.outcomes["body_full"] += 1
            return failure(429, "Too many body readers", request_id)
        data = bytearray()
        try:
            timeout = budget(request, "x-timeout-ms", gate.limit.timeout_ms)
            if timeout == 0:
                raise TimeoutError
            async with readers, asyncio.timeout(timeout / 1000):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > max_body:
                        gate.outcomes["oversize"] += 1
                        return failure(413, "Request body too large", request_id)
                    data.extend(chunk)
            if operation == "query":
                payload = json.loads(data)
                if isinstance(payload, dict) and payload.get("priority") == 0:
                    operation = "urgent"
                    gate = gates[operation]
                    timeout = budget(request, "x-timeout-ms", gate.limit.timeout_ms)
            queue = budget(request, "x-queue-timeout-ms", gate.limit.queue_ms)
        except TimeoutError:
            gate.outcomes["timeout"] += 1
            return failure(504, "Gateway completion deadline expired", request_id)
        except ClientDisconnect:
            gate.outcomes["cancelled"] += 1
            return Response(status_code=499)
        except (ValueError, RecursionError):
            gate.outcomes["invalid"] += 1
            return failure(400, "Invalid timeout or state request", request_id)
        call = Call(operation, model, partition, request_id, started, timeout, queue)
        return Forward(
            app.state.client,
            url,
            bytes(data),
            request.headers.get("content-type", "application/json"),
            call,
            gate,
        )

    @app.post("/v1/chat/completions")
    async def chat(request: Request) -> Response:
        return await proxy(
            request, "chat", generative.rstrip("/") + "/v1/chat/completions", generation_model
        )

    @app.post("/v1/systemone")
    async def native(request: Request) -> Response:
        return await proxy(
            request, "decision", decision.rstrip("/") + "/v1/systemone", decision_model
        )

    states = (state or decision).rstrip("/") + "/states"

    @app.post("/states")
    async def register(request: Request) -> Response:
        return await proxy(request, "register", states, decision_model)

    @app.post("/states/{handle}/decisions")
    @app.delete("/states/{handle}")
    async def handle_call(request: Request, handle: str) -> Response:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", handle):
            return JSONResponse({"detail": "Unknown state"}, 404)
        if request.method == "DELETE":
            return await proxy(request, "delete", f"{states}/{handle}", decision_model)
        return await proxy(request, "query", f"{states}/{handle}/decisions", decision_model)

    return app


def configured_app() -> FastAPI:
    limits = json.loads(os.environ.get("GATEWAY_LIMITS", "{}"))
    owners = None
    if "GATEWAY_OWNERS" in os.environ:
        owners = json.loads(os.environ["GATEWAY_OWNERS"])
        if not isinstance(owners, dict):
            raise ValueError("GATEWAY_OWNERS must be a credential mapping")
    return create_app(
        os.getenv("GENERATIVE_URL", "http://127.0.0.1:8001"),
        os.getenv("DECISION_URL", "http://127.0.0.1:8002"),
        os.getenv("STATE_URL", "http://127.0.0.1:8000"),
        owners=owners,
        generation_model=os.getenv("GENERATION_MODEL", "generation"),
        decision_model=os.getenv("DECISION_MODEL", "decision"),
        limits={k: Limit(**v) for k, v in limits.items()},
    )


app = configured_app()
