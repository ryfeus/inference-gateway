"""Tests for the frozen 15-minute rule, switching limits and competing diagnostics."""

from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import switching

    return switching


def test_daily_budget_counts_episodes_not_intervals(trial):
    limit = trial.EntryLimit(2)
    signal = [False, True, True, False, True, True, False, True, True, False, True]
    assert [limit.allow(v) for v in signal] == signal[:7] + [False] * 4
    assert limit.seen == 4
    assert trial.EntryLimit(2).allow(True)


def test_inclusive_entry_and_duration_gates_reject_missing_or_duplicate_days(trial):
    rows = [
        dict(seed=seed, entries=2 if i < 36 else 3, reactive_slots=4 if i < 36 else 12)
        for i, seed in enumerate(trial.TEST["seeds"])
    ]
    assert trial.switching_limits(rows) == dict(
        quiet_days=36, reactive_slots=192, count_pass=1, time_pass=1
    )
    rows[0]["reactive_slots"] += 1
    assert trial.switching_limits(rows)["time_pass"] == 0
    rows[-1]["reactive_slots"] -= 1
    rows[-1]["entries"] = 4
    rows[0]["entries"] = 3
    assert trial.switching_limits(rows)["count_pass"] == 0
    for bad in [rows[:-1], rows[:-1] + rows[:1]]:
        with pytest.raises(ValueError, match="Missing or duplicate"):
            trial.switching_limits(bad)


def test_shadow_and_stricter_rule_are_causal_and_reset_daily(trial):
    from fleet_planner import Fleet
    from planning_workloads import layouts

    base = (1, 1, 1, 1)
    history = [base] * (trial.PLAN["history_days"] * trial.SLOTS)
    actual = [base] * trial.SLOTS
    # Two modest misses, then a stronger shock after recovery.
    actual[0] = actual[3] = (3, 1, 1, 1)
    actual[6] = (4, 1, 1, 1)
    rates = {
        (i, level, n, k): min(1, n / level)
        for i in range(4)
        for level in range(1, 5)
        for n, k in layouts(5)
    }

    def run(policy, rows):
        return list(trial.schedule(Fleet(8, 2), history, rows, rates, policy))

    fast = run("fast", actual)
    capped = run("capped", actual)
    strict = run("selective", actual)
    assert [i for i, s in enumerate(fast) if s.reactive] == [1, 2, 4, 5, 7, 8]
    assert [i for i, s in enumerate(capped) if s.reactive] == [1, 2, 4, 5]
    assert [i for i, s in enumerate(strict) if s.reactive] == [7, 8]
    assert trial.count_events(capped, {}, fast)["suppressed"] == 1
    assert capped == run("capped", actual)
    for policy in ("fast", "capped", "selective"):
        assert run(policy, actual)[:7] == run(policy, actual[:6] + [base] * (trial.SLOTS - 6))[:7]
    capped[1] = replace(capped[1], move=2)
    with pytest.raises(ValueError, match="Changed before cap"):
        trial.count_events(capped, {}, fast)


def test_timing_requires_new_detection_and_both_deadlines(trial):
    day = dict(active_at_start=0, detect_slots=2, recover_slots=4)
    assert trial.recovered(day)
    for change in [
        dict(active_at_start=1),
        dict(detect_slots=None),
        dict(recover_slots=None),
        dict(detect_slots=3),
        dict(recover_slots=5),
    ]:
        assert not trial.recovered(day | change)


def test_service_success_cannot_override_excess_switching(trial):
    from switching_report import PRIMARY, verdicts

    candidates = set(trial.POLICIES) - set(trial.CONTROLS)
    days = [
        dict(policy=p, scenario="recurring", seed=seed, entries=1, reactive_slots=2)
        for p in candidates
        for seed in trial.TEST["seeds"]
    ]
    summary = [
        dict(policy=p, scenario=name, score_pass=1, recovered_days=30)
        for p in candidates
        for name in (*PRIMARY, "temporary")
    ]

    def results():
        return {r["policy"]: r["overall_pass"] for r in verdicts(days, summary)}

    assert all(results().values())
    for r in days:
        if r["policy"] == "fast":
            r.update(entries=3, reactive_slots=6)
    assert not results()["fast"]
    for r in summary:
        if r["policy"] == "capped" and r["scenario"] == "temporary":
            r["recovered_days"] = 29
    assert not results()["capped"]
