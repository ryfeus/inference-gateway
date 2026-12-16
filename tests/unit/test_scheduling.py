from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture
def scheduler(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import scheduling

    return scheduling


def test_matched_trace_shapes_and_seeds(scheduler):
    a = scheduler.requests(0)
    assert a == scheduler.requests(0)
    assert len(a) == 24
    assert set(r["sha256"] for r in a).isdisjoint(r["sha256"] for r in scheduler.requests(1))
    for kind, spec in scheduler.CLASSES.items():
        jobs = [r for r in a if r["kind"] == kind]
        assert len(jobs) == 6
        assert sum(bool(r["expected_cached"]) for r in jobs) == 3
        assert all(len(r["payload"]["prompt"]) == spec["input"] for r in jobs)
        assert all(r["output"] == spec["output"] for r in jobs)


def test_admission_order_and_protection(scheduler):
    a, b = scheduler.requests(0)[:2]
    counts = Counter({a["kind"]: 2})
    assert scheduler.select("gateway-fifo", [b, a], 1, counts) == a
    assert scheduler.select("gateway-fair", [a, b], 1, counts) == b
    assert scheduler.select("gateway-fair", [b, a], 20, counts) == a
    assert scheduler.select("gateway-deadline", [b, a], 1, counts) == a
    b = dict(b, expected_cached=b["input"] - 16)
    assert scheduler.select("gateway-shortest", [a, b], 1, counts) == b


def test_forecast_excludes_completed_and_unknown_requests(scheduler):
    known = [dict(isolated_s=8, prediction_start_s=0, dispatch_s=0) for _ in range(8)]
    assert scheduler.arrival_forecast(known, 2) == 6
    known[0]["finish_s"] = 1
    assert scheduler.arrival_forecast(known, 2) == 0
