import asyncio
import json
from pathlib import Path

import pytest


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import prefill_contention

    return prefill_contention


def test_gaps_include_stalls_spanning_both_edges(runner):
    from prefill_report import token_gaps

    row = {"start_s": 0, "events": [{"ms": v, "ids": [7]} for v in (0, 10, 110, 120)]}
    stats = token_gaps([row], 0.030, 0.080)
    assert stats["p95_ms"] == pytest.approx(100)
    assert stats["single_gaps"] == 1
    row["events"][2]["ids"] = [7, 8]
    stats = token_gaps([row], 0, 0.115)
    assert stats["p95_ms"] == pytest.approx(10)
    assert stats["max_gap_ms"] == pytest.approx(100)
    assert stats["coalesced_gaps"] == 2


def test_injection_waits_for_every_incumbent(runner, monkeypatch, tmp_path):
    inc = [{"max_tokens": 256, "messages": [i]} for i in range(2)]
    burst = [{"max_tokens": 32, "prompt": [1, 2, 3]}]
    counters = [0, 0]
    released = asyncio.Event()

    async def sample(client, base, payload, *, kind, on_tokens):
        if kind == "generation":
            i = payload["messages"][0]
            await asyncio.sleep(0)
            for _ in range(24):
                on_tokens(1)
                counters[i] += 1
                await asyncio.sleep(0)
            await released.wait()
            count = 112
        else:
            assert counters == [24, 24]
            released.set()
            count = 3
        return {
            "ok": True,
            "usage": {"prompt_tokens": count, "completion_tokens": payload["max_tokens"]},
            "events": [{"ids": [1] * payload["max_tokens"]}],
        }

    monkeypatch.setattr(runner, "sample", sample)
    timing = asyncio.run(runner.streams(None, tmp_path, inc, burst))
    assert timing["incumbent_tokens_at_release"] == [24, 24]
    assert len(json.loads((tmp_path / "streams.json").read_text())["arrivals"]) == 1


def test_failed_incumbent_cancels_barrier(runner, monkeypatch, tmp_path):
    async def fail(*args, **kwargs):
        return {"ok": False, "error": "interrupted stream"}

    monkeypatch.setattr(runner, "sample", fail)
    with pytest.raises(ExceptionGroup):
        asyncio.run(asyncio.wait_for(runner.streams(None, tmp_path, [{"max_tokens": 256}], []), 1))
    assert not json.loads((tmp_path / "streams.json").read_text())["incumbents"][0]["ok"]
