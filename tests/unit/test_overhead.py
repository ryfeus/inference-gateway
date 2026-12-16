import asyncio
import json
import tarfile
from collections import Counter
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def overhead(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import overhead_trial

    return overhead_trial


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_overhead_matrix(overhead, monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    from overhead_cases import PATHS, cases, route
    from run_pair import archive

    for rep in range(3):
        matrix = list(cases(rep))
        assert len(matrix) == len(set(matrix)) == 40
        assert [c.path for c in matrix[:5]] == list(PATHS if rep % 2 == 0 else reversed(PATHS))
        matched = {}
        for c in matrix:
            jobs = list(c.jobs())
            assert jobs == matched.setdefault((c.mode, c.width), jobs)
            assert all(len(j["prompt"]) == (1040 if c.mode == "active" else 528) for j in jobs)
            if c.mode == "active":
                assert sum(j["prime"] == j["home"] for j in jobs) == 12
                assert sum(j["prime"] is not None for j in jobs) == 24
                assert Counter(j["at"] for j in jobs) == {0: 24, 1000: 24}
            if c.forced:
                assert Counter(j["home"] for j in jobs) == {0: 24, 1: 24}
                assert all((j["prime"] == j["home"]) == (c.mode == "warm") for j in jobs)
    assert route(0, [0, 0], {1}) == 1
    assert route(0, [0, 2], {1}) == 0
    assert route(1, [0, 1], set()) == 0
    bundle = tmp_path / "staged.tar.gz"
    archive(bundle, overhead=True)
    with tarfile.open(bundle) as tf:
        for f in (
            "benchmarks/overhead_trial.py",
            "benchmarks/overhead_proxy.py",
            "src/inference_lab/main.py",
            "plans/phase21-gateway-overhead.md",
        ):
            assert tf.extractfile(f).read() == Path(f).read_bytes()


@pytest.mark.anyio
@pytest.mark.parametrize("status", [200, 503])
async def test_same_id_races_one_submission_releases_gate(overhead, status):
    from overhead_proxy import proxy

    app = proxy(["http://left.invalid", "http://right.invalid"], 0)
    c = overhead.Case(0, "warm", 1, "route")
    job = next(c.jobs())
    body = overhead.payload(job["prompt"], 8)
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def serve(req):
        calls.append(req.url.host)
        started.set()
        await release.wait()
        return httpx.Response(status, stream=httpx.ByteStream(b"fixed"))

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(serve)) as upstream,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://loop.invalid"
        ) as client,
    ):
        app.state.client = upstream
        assert (await client.post("/prepare/" + c.name)).is_success

        def send():
            return client.post("/v1/completions", json=body, headers={"x-trial-id": job["key"]})

        task = asyncio.create_task(send())
        await asyncio.wait_for(started.wait(), 2)
        assert (await send()).status_code == 409
        assert (await client.post("/prepare/" + c.name)).status_code == 409
        assert (await client.get("/stats")).status_code == 409
        release.set()
        response = await task
        assert response.status_code == status and response.content == b"fixed"
        if status == 503:
            assert response.headers["retry-after"] == "1"
        assert (await send()).status_code == 409
        result = (await client.get("/stats")).json()
        assert result["gate"]["active"] == result["gate"]["waiting"] == 0
        assert result["loads"] == [0, 0] and calls == ["left.invalid"]


@pytest.mark.anyio
async def test_offer_times_and_incomplete_output(overhead):
    case = overhead.Case(0, "warm", 1, "direct")
    job = next(case.jobs())

    async def broken(req):
        return httpx.Response(200, text='data: {"choices":[{"token_ids":[9]}]}\n\n')

    async with httpx.AsyncClient(transport=httpx.MockTransport(broken)) as client:
        at = overhead.now() + 0.01
        with pytest.raises(ValueError, match="Truncated"):
            await overhead.issue(client, ["http://up.invalid"], None, case, job, b"{}", at)
        assert overhead.now() >= at


@pytest.mark.anyio
async def test_tcp_disconnect_then_next_stream(overhead):
    from contextlib import ExitStack

    with ExitStack() as stack:
        fixture = stack.enter_context(overhead.serve())
        origins = [fixture, fixture]
        gateway = stack.enter_context(overhead.serve(origins))
        async with httpx.AsyncClient(trust_env=False) as client:
            for mode in ("cancel", "cold"):
                c = overhead.Case(0, mode, 1, "route")
                job = next(c.jobs())
                (await client.post(gateway + "/prepare/" + c.name)).raise_for_status()
                req = json.dumps(overhead.payload(job["prompt"], c.output)).encode()
                r = await overhead.issue(client, origins, gateway, c, job, req, overhead.now())
                trace = await overhead.stats(client, gateway, 1)
                assert trace["gate"]["outcomes"] == {"cancelled" if mode == "cancel" else "200": 1}
                assert r["done"] == (mode == "cold")


def test_measure_differences_before_percentiles(overhead):
    from overhead_cases import PATHS
    from overhead_report import pair_tables, paired

    example = dict(lane=0, hit=512, ok=True, signature="same")

    def series(path):
        # Swapping the slowest two members preserves the path histogram.
        return [
            dict(example, seq=i, ttft=float(i if path == "direct" else 47 - i), e2e=100 + i)
            for i in range(48)
        ]

    index = {("fixed", "warm", 1, rep, path): series(path) for rep in range(3) for path in PATHS}
    up = [row for key, row in pair_tables(index) if key == "added" and row["rep"] == "pooled"]
    row = next(r for r in up if r["path"] == "route" and r["control"] == "direct")
    assert row["ttft_p50"] == 0 and row["ttft_p95"] > 40
    assert row["within_p50"] and not row["within_p95"] and row["pairs"] == 144
    same = series("direct")[0]
    for change in (dict(lane=1), dict(ok=False), dict(seq=1), dict(hit=0)):
        with pytest.raises(ValueError, match="Mispaired"):
            paired(same, {**same, **change})


def test_token_order_with_ties_by_replica_and_wave(overhead):
    from overhead_report import first_token_ranks

    rows = [dict(seq=i, lane=i % 2, ttft=t) for i, t in enumerate([21, 15, 16, 15, 30, 20, 40, 18])]
    assert first_token_ranks(rows, 4) == {0: 2, 1: 1, 2: 1, 3: 1, 4: 1, 5: 2, 6: 2, 7: 1}


def test_all_offers_and_burst_deadlines(overhead):
    from overhead_report import summary

    default = dict(
        submitted=0,
        ok=0,
        won=0,
        status=429,
        disconnected=0,
        moved=0,
        prompt=0,
        hit=None,
        output=0,
        gaps=[],
        disposition=1,
        cleanup=None,
        send_lag=0,
    )
    good = dict(default, status=200, ok=1, won=1, submitted=1, ttft=10, e2e=25, disposition=25)
    result = summary([good, default, dict(default, status=504)], 2)
    assert result["refused"] == result["timeouts"] == result["wins"] == 1
    assert result["fraction"] == 1 / 3 and result["rate"] == 0.5
    assert result["ttft_p95"] == 10 and result["offers"] == 3


def test_disconnect_work_separate_from_truncated_probe(overhead, tmp_path):
    from overhead_report import schedule

    def log(steps):
        (tmp_path / "engine.log").write_text(
            "".join(
                f"Iteration({i}): {int(bool(p))} context requests, {p} context tokens, "
                f"{d} generation requests, {d} generation tokens\n"
                for i, (p, d) in enumerate(steps)
            )
        )

    warmup = ([(128, 0)] + [(0, 1)] * 7) * 2
    cancel = [(528, 0), (0, 1), (0, 1)]
    probe = [(128, 0), (0, 1)]
    row = dict(mode="cancel", prime_tokens=0, computed=528, submitted=1, output=1)
    log(warmup + cancel + probe)
    assert schedule(tmp_path, [row])["probe_missing"] == 2
    assert row["abort_extra"] == 2
    log(warmup + cancel + [(0, 1)] + probe)
    with pytest.raises(ValueError, match="Disconnect counter drift"):
        schedule(tmp_path, [row])
    log(warmup + cancel)
    with pytest.raises(ValueError, match="Unexpected end probe"):
        schedule(tmp_path, [row])
