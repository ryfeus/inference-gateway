from pathlib import Path

import pytest


@pytest.fixture
def admission(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import overload

    return overload


def test_token_reservations_and_release(admission):
    row = dict(input=16384, output=1024, expected_cached=12288)
    assert admission.rejection(row, "token-budget", [row, row], [], 0) == "token_budget"
    assert admission.rejection(row, "cache-aware", [row, row], [], 0) is None
    assert admission.rejection(row, "token-budget", [row], [], 0) is None
    assert admission.rejection(row, "unbounded", [row] * 8, [], 0) is None
    assert admission.rejection(row, "bounded-queue", [row] * 4, [row] * 4, 0) == "queue_full"


def test_priority_deadline_and_open_loop(admission):
    rows = admission.workload(0)
    assert len(rows) == 36 and rows[-1]["arrival"] == 327
    assert [r["sha256"] for r in rows] == [r["sha256"] for r in admission.workload(0)]
    low, _, _, urgent = rows[:4]
    assert (
        admission.rejection(low, "priority-aware", [low] * 4, [low] * 2, 0)
        == "priority_reservation"
    )
    assert admission.rejection(urgent, "priority-aware", [low] * 4, [low] * 2, 0) is None
    assert admission.rank(urgent, "priority-aware") < admission.rank(low, "priority-aware")
    busy = [dict(low, dispatch=urgent["arrival"], isolated_e2e=50)] * 4
    assert (
        admission.rejection(urgent, "deadline-aware", busy, [], urgent["arrival"])
        == "predicted_deadline"
    )
    assert admission.expiry(urgent) == urgent["arrival"] + 5


def test_goodput_credits_completed_on_time_and_carries_backlog(admission):
    from overload_report import outcome, rates, recovery_wait

    common = dict(arrival=0, kind="routing", output=10)
    good = dict(common, accepted=0, state="completed", first=4, finish=10)
    slow = dict(good, first=6, finish=12)
    rejected = dict(common, state="rejected", finish=0)
    cancelled = dict(common, state="cancelled", accepted=0, finish=5)
    rows = [good, slow, rejected, cancelled]
    for row in rows:
        row["slo_met"] = outcome(row)
    result = rates(rows, rows, 20)
    assert result["cohort_attainment_pct"] == 25 and result["token_goodput"] == 0.5
    assert result["completed"] == 2 and result["accepted"] == 3 and result["cancelled"] == 1
    assert recovery_wait(rows, 8) == 4


def test_iteration_fences_include_delayed_decode_and_exclude_neighboring_work(admission):
    from overload_report import measured_steps

    seeds = []
    for c in admission.CLASSES.values():
        full, tail = divmod(c["prefix"] + 16, 2048)
        seeds.extend([(2048, 0)] * full + [(tail, 0)])
    measured = [(2048, 0), (128, 0), (0, 2), (0, 1)]

    def steps(counts):
        return [(0, i, context, decode) for i, (context, decode) in enumerate(counts)]

    for end in ([(157, 0), (173, 0), (191, 0)], seeds):
        data = steps([(0, 1), *seeds, *measured, *end])
        assert [(r[2], r[3]) for r in measured_steps(data)] == measured
    with pytest.raises(ValueError, match="end of scheduled work"):
        measured_steps(steps(seeds + measured))
