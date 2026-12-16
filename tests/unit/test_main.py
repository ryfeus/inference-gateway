"""Use real TCP sockets to exercise streaming, cancellation and connection errors."""

import socket
import threading
import time
from contextlib import contextmanager

import anyio
import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from inference_lab.main import create_app


@contextmanager
def serve(app, port=0):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.01)
            yield url
        finally:
            server.should_exit = True
            thread.join(5)


def test_stream_disconnect_closes_idle_upstream():
    backend = FastAPI()
    released = threading.Event()

    @backend.post("/v1/chat/completions")
    async def stream():
        async def events():
            try:
                yield b"data: first\n\n"
                await anyio.sleep_forever()
            finally:
                released.set()

        return StreamingResponse(events(), media_type="text/event-stream")

    with serve(backend) as url, serve(create_app(url, url)) as gateway:
        with httpx.stream("POST", gateway + "/v1/chat/completions", json={}, timeout=3) as stream:
            assert stream.status_code == 200
            assert next(stream.iter_lines()) == "data: first"
        assert released.wait(3)


def test_decision_forwarding_and_upstream_failure():
    backend = FastAPI()

    @backend.post("/v1/systemone")
    async def decide(request: Request):
        payload = await request.json()
        if payload.get("state"):
            return {"answers": {"tool": {"choice": "mail", "probabilities": {"mail": 1.0}}}}
        return JSONResponse(payload, status_code=422, headers={"Retry-After": "2"})

    with serve(backend) as url, serve(create_app("http://127.0.0.1:1", url)) as gateway:
        payload = {"state": "send email", "questions": {"tool": {"type": "choice"}}}
        response = httpx.post(gateway + "/v1/systemone", json=payload)
        assert response.status_code == 200
        assert response.json() == httpx.post(url + "/v1/systemone", json=payload).json()
        response = httpx.post(gateway + "/v1/systemone", json={"bad": 1})
        assert (response.status_code, response.json(), response.headers["retry-after"]) == (
            422,
            {"bad": 1},
            "2",
        )
        assert httpx.post(gateway + "/v1/chat/completions", json={}).status_code == 502


def wait_for(client, name, **expected):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        metrics = client.get("/metrics").json()[name]
        if all(metrics[k] == v for k, v in expected.items()):
            return metrics
        time.sleep(0.01)
    raise AssertionError(metrics)


def test_owner_scopes_expiry_and_backend_restart(monkeypatch):
    from pathlib import Path

    from test_state_reuse import FakeBackend

    monkeypatch.syspath_prepend(str(Path("serving/state").resolve()))
    import registry
    import scheduler
    import server

    now = [0]

    def fresh():
        engine = FakeBackend()
        engine.proceed.set()
        store = registry.Registry("model", 100, 4, 5, clock=lambda: now[0])
        return server.create_app(scheduler.Scheduler(engine, store, window=0))

    owners = {"one": "owner", "another": "owner", "two": "other"}
    auth = {"authorization": "Bearer one"}
    foreign = {"authorization": "Bearer two", "x-lab-partition": "direct"}
    registration = {"state": "private content"}
    question = {"questions": {"action": "select"}}
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with (
        serve(create_app(url, url, url, owners=owners)) as gateway,
        httpx.Client(base_url=gateway, headers=auth) as client,
    ):
        with serve(fresh(), port):
            assert httpx.post(gateway + "/states", json=registration).status_code == 401
            handle = client.post("/states", json=registration).json()["state_id"]
            path = "/states/" + handle
            second = client.post(
                "/states", headers={"authorization": "Bearer another"}, json=registration
            ).json()
            assert second["status"] == "hit" and second["state_id"] == handle
            other = client.post("/states", headers=foreign, json=registration).json()
            assert other["state_id"] != handle and other["status"] == "encoded"
            assert httpx.delete(url + path).status_code == 404
            assert (
                client.post(path + "/decisions", headers=foreign, json=question).status_code == 404
            )
            assert client.delete(path, headers=foreign).status_code == 404
            assert (
                client.post(path + "/decisions", json=question).json()["answers"]
                == question["questions"]
            )
            assert client.delete(path).json() == {"released": True}
            assert client.post(path + "/decisions", json=question).status_code == 404
            now[0] += 6
            assert client.delete("/states/" + other["state_id"], headers=foreign).status_code == 404
            stale = client.post("/states", json=registration).json()["state_id"]
        with serve(fresh(), port):
            assert client.post(f"/states/{stale}/decisions", json=question).status_code == 404
            assert client.post("/states", json=registration).json()["state_id"] != stale
            metrics = client.get("/metrics").text
            assert all(s not in metrics for s in [stale, handle, "private content", "Bearer"])


def test_mixed_admission_cancellation_and_deadlines():
    from inference_lab.admission import Limit

    backend = FastAPI()
    path = "/states/key/decisions"
    seen = []
    closed = threading.Event()

    @backend.post(path)
    async def state(request: Request):
        seen.append(request.headers)
        if (await request.json()).get("priority") == 0:
            return {"ok": True}
        while not await request.is_disconnected():
            await anyio.sleep(0.005)
        closed.set()

    @backend.post("/v1/systemone")
    async def native(request: Request):
        seen.append(request.headers)
        return JSONResponse({"error": "busy"}, 503, headers={"set-cookie": "test=foo"})

    @backend.post("/v1/chat/completions")
    async def chat(request: Request):
        seen.append(request.headers)

        async def events():
            yield b"data: begin\n\n"
            await anyio.sleep_forever()

        return StreamingResponse(events(), media_type="text/event-stream")

    def abandoned(gateway):
        address = httpx.URL(gateway)
        sock = socket.create_connection((address.host, address.port))
        sock.sendall(
            (
                f"POST {path} HTTP/1.1\r\nHost: localhost\r\n"
                "Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}"
            ).encode()
        )
        return sock

    limits = {"query": Limit(1, 1, 4000, 5000)}
    with (
        serve(backend) as url,
        serve(create_app(url, url, url, limits=limits, max_body=128)) as gateway,
        httpx.Client(base_url=gateway) as client,
    ):
        assert client.post(path, content=b"a" * 129).status_code == 413
        assert client.post(path, json={}, headers={"x-timeout-ms": "nan"}).status_code == 400
        assert client.post(path, json={}, headers={"x-timeout-ms": "0"}).status_code == 504
        with abandoned(gateway):
            wait_for(client, "query", active=1)
            for budget in ("0", "20"):
                r = client.post(path, json={}, headers={"x-queue-timeout-ms": budget})
                assert r.status_code == 504 and "queue" in r.text
            with abandoned(gateway):
                wait_for(client, "query", waiting=1)
                r = client.post(path, json={})
                assert r.status_code == 429 and r.headers["retry-after"] == "1"
                r = client.post("/v1/systemone", json={})
                assert r.status_code == 503 and r.headers["retry-after"] == "1"
                r = client.post(
                    path,
                    json={"priority": 0},
                    headers={
                        "x-lab-partition": "fake",
                        "authorization": "Bearer untrusted",
                        "x-request-id": "mine",
                    },
                )
                assert r.json() == {"ok": True}
                headers = seen[-1]
                assert headers["x-lab-priority"] == "urgent"
                assert headers["x-lab-partition"] == seen[0]["x-lab-partition"] != "fake"
                assert headers["x-request-id"] == r.headers["x-gateway-request-id"] != "mine"
                assert "authorization" not in headers and "cookie" not in headers
                assert float(headers["x-lab-remaining-ms"]) > 0
                r = client.post("/v1/chat/completions", json={}, headers={"x-timeout-ms": "150"})
                assert r.content == b"data: begin\n\n"
                assert wait_for(client, "chat", active=0)["outcomes"] == {"timeout": 1}
            wait_for(client, "query", waiting=0)
        assert closed.wait(2)
        assert wait_for(client, "query", active=0)["outcomes"]["cancelled"] == 2
        r = client.post(path, json={}, headers={"x-timeout-ms": "100"})
        assert r.status_code == 504 and "completion" in r.text
        assert len(seen) == 5


def test_invalid_auth_configuration_fails_closed(monkeypatch):
    import pytest

    from inference_lab.main import configured_app

    for value in ("null", "[]", "{}", '{"": "owner"}'):
        monkeypatch.setenv("GATEWAY_OWNERS", value)
        with pytest.raises(ValueError):
            configured_app()


def test_environment_caps_and_preserves_native_payload(monkeypatch):
    from inference_lab.main import configured_app

    backend = FastAPI()
    seen = []

    @backend.post("/v1/systemone")
    async def native(request: Request):
        data = await request.body()
        seen.append((data, request.headers))
        if len(seen) == 1:
            while not await request.is_disconnected():
                await anyio.sleep(0.005)
        return JSONResponse({"ok": True}, headers={"x-request-id": "backend"})

    with serve(backend) as url:
        monkeypatch.setenv("DECISION_URL", url)
        monkeypatch.setenv("DECISION_MODEL", "test-alias")
        monkeypatch.setenv("GATEWAY_OWNERS", '{"local": "one"}')
        monkeypatch.setenv(
            "GATEWAY_LIMITS", '{"decision":{"active":1,"waiting":0,"queue_ms":0,"timeout_ms":250}}'
        )
        headers = {
            "authorization": "Bearer local",
            "x-timeout-ms": "8000",
            "x-queue-timeout-ms": "0",
            "x-lab-model": "spoofed",
            "x-lab-partition": "spoofed",
        }
        data = b'{ "state": "test", "questions": {} }'
        with (
            serve(configured_app()) as gateway,
            httpx.Client(base_url=gateway, headers=headers) as client,
        ):
            first = client.post("/v1/systemone", content=data)
            assert first.status_code == 504
            assert "completion" in first.text
            second = client.post("/v1/systemone", content=data)
            assert second.json() == {"ok": True}
            assert second.headers["x-request-id"] == "backend"
            assert second.headers["x-gateway-request-id"] != first.headers["x-gateway-request-id"]
            assert len(seen) == 2
            for body, forwarded in seen:
                assert body == data and forwarded["x-lab-model"] == "test-alias"
                assert 0 < float(forwarded["x-lab-remaining-ms"]) <= 250
                assert "authorization" not in forwarded and "x-lab-partition" not in forwarded
