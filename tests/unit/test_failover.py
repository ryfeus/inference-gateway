import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import failover_trial

    return failover_trial


@pytest.fixture
def anyio_backend():
    return "asyncio"


def example(fault, policy="warm"):
    from failover_cases import Case

    c = Case(0, 1024, 1, 0, fault, policy)
    return c, replace(next(o for o in c.offers() if o.safe), at=0)


URLS = ("http://primary.invalid", "http://fallback.invalid")


def completed():
    return httpx.Response(
        200,
        content=b'data: {"choices":[{"token_ids":[1]}],'
        b'"usage":{"completion_tokens":1}}\n\ndata: [DONE]\n\n',
    )


def test_matrix_and_prompts(trial):
    from failover_cases import LENGTHS, POLICIES

    matrix = []
    for tag in LENGTHS:
        for rep in range(3):
            cell = f"{tag}-{rep}"
            matrix.extend(trial.cases(cell))
            if tag == "long":
                matrix.extend(trial.cases(cell, True))
    assert len(set(matrix)) == len(matrix) == 492
    assert sum(len(c.offers()) for c in matrix) == 11724
    for c in matrix:
        assert sum(n for _, n in c.prime(1)) == 16384
        assert ((c.target, c.prefix) in c.prime(1)) == (c.policy == "warm")
        assert all(c.offers() == replace(c, policy=p).offers() for p in POLICIES)
        assert [o.deadlines for o in c.offers() if o.safe] == [(5050, 10050)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "fault,status", [("429", 429), ("503", 503), ("saturation", 429), ("terminated", 502)]
)
@pytest.mark.parametrize("policy", ["reject", "wait", "warm", "cold"])
async def test_local_refusal_and_recovery(trial, fault, status, policy):
    c, o = example(fault, policy)
    sent = []

    def handler(request):
        if request.method == "GET":
            raise httpx.ConnectError("stopped")
        sent.append(request.url.host)
        return completed()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        d = trial.Driver(c, client, URLS)
        if fault == "saturation":
            d.pending[0] = 1
        r = await d.run(o, {})
        first = r["attempts"][0]
        assert first["proof"] == fault and first["status"] == status
        assert first["submitted"] is None and first["committed"] is None
        assert first["guidance"] == ("" if fault == "terminated" else "1")
        assert len(r["attempts"]) == 1 + (policy != "reject")
        if policy == "reject" or (policy == "wait" and fault == "terminated"):
            assert sent == [] and r["status"] == status
        else:
            assert sent == [("primary.invalid" if policy == "wait" else "fallback.invalid")]
            assert r["status"] == 200
        if policy == "wait":
            assert r["attempts"][1]["start"] >= first["end"] + c.jitter + (0 if c.dead else 1000)
        with pytest.raises(ValueError, match="Duplicate"):
            await d.run(o, {})


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure,expected",
    [
        (429, 429),
        (503, 503),
        ("connect", 502),
        ("timeout", 504),
        ("truncated", 0),
        ("partial", 0),
        ("ok", 200),
    ],
)
async def test_submitted_never_replayed(trial, failure, expected):
    c, o = example("healthy")
    calls = []

    def handler(request):
        calls.append(request.url.host)
        if failure == "connect":
            raise httpx.ConnectError("ambiguous")
        if failure == "timeout":
            raise httpx.ReadTimeout("lost")
        if failure == "truncated":
            return httpx.Response(200, content=b"")
        if failure == "partial":
            return httpx.Response(200, content=b'data: {"choices":[{"token_ids":[1]}]}\n\n')
        if failure == "ok":
            return completed()
        return httpx.Response(failure, headers={"Retry-After": "7"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        d = trial.Driver(c, client, URLS)
        r = await d.run(o, {})
    assert r["status"] == expected and len(r["attempts"]) == 1
    assert calls == ["primary.invalid"] and d.pending == [0, 0]
    if expected in (429, 503):
        assert r["attempts"][0]["guidance"] == "7"
    if not expected:
        assert r["attempts"][0]["committed"] is not None


@pytest.mark.anyio
async def test_slow_and_unsafe_offer(trial):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: completed())
    ) as client:
        c, o = example("slow")
        r = await trial.Driver(c, client, URLS).run(o, {}, budget_ms=80)
        (a,) = r["attempts"]
        assert r["status"] == 504 and a["complete"] and a["committed"] is None
        assert a["closed"] <= a["end"] and r["finish"] >= 79
        c, o = example("429", "wait")
        r = await trial.Driver(c, client, URLS).run(o, {}, budget_ms=200)
        assert r["status"] == 429 and len(r["attempts"]) == 1
        r = await trial.Driver(replace(c, policy="cold"), client, URLS).run(
            replace(o, safe=False), {}
        )
        assert len(r["attempts"]) == 1 and r["status"] == 429
        a = trial.Attempt(0, 0)
        a.refuse("503", 503)
        assert not a.recoverable(replace(o, role="mutation"))
        a.committed = 1
        assert not a.recoverable(o)
        with pytest.raises(ValueError):
            a.submit(2)


@pytest.mark.anyio
async def test_cancel_in_stream_and_racing_duplicate(trial):
    entered = asyncio.Event()
    closed = asyncio.Event()

    class Hanging(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"token_ids":[1]}]}\n\n'
            entered.set()
            await asyncio.Future()

        async def aclose(self):
            closed.set()

    c, o = example("503")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=Hanging()))
    ) as client:
        d = trial.Driver(c, client, URLS)
        task = asyncio.create_task(d.run(o, {}))
        await asyncio.wait_for(entered.wait(), 1)
        with pytest.raises(ValueError, match="Duplicate"):
            await d.run(o, {})
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed.is_set() and d.pending == [0, 0]


@pytest.mark.anyio
async def test_disconnect_during_backoff_or_queue(trial):
    c, o = example("429", "wait")

    def unexpected(request):
        raise AssertionError("Cancelled offer submitted")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
        for arm in (c, replace(c, fault="healthy")):
            d = trial.Driver(arm, client, URLS)
            async with d.locks[0]:
                task = asyncio.create_task(d.run(o, {}))
                await asyncio.sleep(0)
                assert d.claimed == {o.seq}
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert d.pending == [0, 0]


@pytest.mark.anyio
async def test_unproven_refusal_is_rejected_by_audit(trial):
    from failover_report import attempts

    c, o = example("429")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: completed())
    ) as client:
        row = await trial.Driver(c, client, URLS).run(o, {})
    assert attempts(c, o, row)["status"] == 200
    for key, value in (
        ("submitted", 0),
        ("proof", ""),
        ("committed", 0),
        ("usage", {"prompt_tokens": 1}),
    ):
        corrupted = [dict(row["attempts"][0], **{key: value}), row["attempts"][1]]
        with pytest.raises(ValueError, match="Unproven"):
            attempts(c, o, dict(row, attempts=corrupted))


@pytest.mark.anyio
async def test_fallback_timeout_uses_original_budget(trial):
    c, o = example("429")
    closed = asyncio.Event()

    async def stall(request):
        assert request.url.host == "fallback.invalid"
        try:
            await asyncio.Future()
        finally:
            closed.set()

    async with httpx.AsyncClient(transport=httpx.MockTransport(stall)) as client:
        d = trial.Driver(c, client, URLS)
        async with asyncio.timeout(1):
            row = await d.run(o, {}, budget_ms=50)
        assert row["status"] == 504 and len(row["attempts"]) == 2
        assert closed.is_set() and d.pending == [0, 0]


def test_paired_score_checks_existing_traffic_and_rate(trial):
    from failover_cases import POLICIES
    from failover_report import paired

    rows = []
    for rep in range(3):
        for p in POLICIES:
            redirect = p in ("warm", "cold")
            protected = p != "cold" or rep == 0
            rows.append(
                dict(
                    rep=rep,
                    policy=p,
                    prefix=1024,
                    depth=1,
                    busy=0,
                    fault="429",
                    offers=20,
                    existing_offers=16,
                    existing_wins=15 + int(protected),
                    target_won=int(redirect),
                    wins=18 + int(redirect),
                    rate=2 + int(redirect and rep != 2),
                    target_latency_ms=35,
                )
            )
    result = list(paired(rows))
    assert [r["passed"] for r in result] == [1, 1, 0, 1, 0, 0]
    assert [r["accepted"] for r in result] == [1, 1, 1, 0, 0, 0]
    with pytest.raises(ValueError, match="Duplicate"):
        list(paired(rows + [rows[0]]))
    with pytest.raises(ValueError, match="Unpaired"):
        list(paired(rows[:-1]))


def test_archive_includes_only_public_synthetic_inputs(trial, monkeypatch, tmp_path):
    import tarfile

    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    from run_pair import archive

    path = tmp_path / "trial.tar.gz"
    archive(path, failover=True)
    with tarfile.open(path) as src:
        members = set(src.getnames())
    assert {
        "benchmarks/failover_cases.py",
        "benchmarks/failover_trial.py",
        "plans/phase19-failover.md",
        "benchmarks/route_trial.py",
    } <= members
    assert not any("residency-window" in p or ".lab/" in p for p in members)


def test_latency_deltas_exclude_refused_and_unmatched_targets(trial):
    from failover_report import latency_deltas

    healthy = dict(
        rep=0,
        prefix=1024,
        depth=5,
        busy=0,
        policy="warm",
        fault="healthy",
        target_status=200,
        target_ttft_ms=5300,
        target_latency_ms=5600,
    )
    sample = [
        healthy,
        dict(healthy, fault="503", target_ttft_ms=100, target_latency_ms=450),
        dict(healthy, fault="terminated", depth=0),
        dict(healthy, fault="slow", target_status=504, target_ttft_ms=None),
    ]
    latency_deltas(sample)
    assert [r["target_ttft_ms_vs_healthy"] for r in sample] == [0, -5200, None, None]
    assert [r["target_latency_ms_vs_healthy"] for r in sample] == [0, -5150, None, None]
