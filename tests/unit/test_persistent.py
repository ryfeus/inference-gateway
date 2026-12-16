"""Phase 18D. Check causal detection, matched interventions and service gates."""

from pathlib import Path

import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import persistent_report

    return persistent_report


def test_shift_never_clips_or_mutates_the_control(trial):
    original = [(2, 2, 2, 2)] * 96
    changed = trial.perturb(original, 4, 20, [1, -1, 0, 0])
    assert changed[:4] == original[:4] and changed[20:] == original[20:]
    assert changed[4:20] == [(3, 1, 2, 2)] * 16
    assert original == [(2, 2, 2, 2)] * 96
    for bad in ([3, 0, 0, 0], [-2, 0, 0, 0], [0, 0, 0, 0], [1.2, 0, 0, 0], [1]):
        with pytest.raises(ValueError):
            trial.perturb(original, 4, 20, bad)


def test_constant_error_never_accumulates_and_exact_threshold_triggers(trial):
    from planning_workloads import layouts

    fleet = trial.fleet_for({})
    rates = {
        (i, level, n, k): min(1, n / level)
        for i in range(4)
        for level in range(1, 5)
        for n, k in layouts(5)
    }
    base = [(1, 1, 1, 1)] * 96
    history = base * 3
    for delta, level in [
        ([1, 0, 0, 0], 0.25),
        ([2, 0, 0, 0], 0.5),
        ([1, 0, 1, 0], 0.5),
        ([2, 0, 1, 0], 0.75),
    ]:
        actual = trial.perturb(base, 4, 36, delta)
        for policy, threshold in [("fast", 0.5), ("selective", 0.75)]:
            steps = list(trial.schedule(fleet, history, actual, rates, policy))
            assert [s.error for s in steps[5:37]] == [level] * 32
            assert [t for t, s in enumerate(steps) if s.reactive] == (
                list(range(5, 38)) if level >= threshold else []
            )


def test_coincidence_on_either_early_decision_does_not_get_credit(trial):
    blank = [False] * 16
    shifted = blank.copy()
    shifted[4:14] = [True] * 10
    result = trial.response(shifted, blank, 2, 10)
    assert result["detect_slots"] == 2 and result["return_slots"] == 4
    assert result["window_active"] == 6 and result["response_ok"]
    for t in (3, 4):
        natural = blank.copy()
        natural[t] = True
        r = trial.response(shifted, natural, 2, 10)
        assert r["raw_early"] and r["coincident"] and not r["response_ok"]
    natural = blank.copy()
    natural[5] = True
    assert trial.response(shifted, natural, 2, 10)["response_ok"]
    shifted[2] = True
    with pytest.raises(ValueError, match="before observation"):
        trial.response(shifted, blank, 2, 10)


def test_incomplete_coverage_preexisting_or_missing_return_fails(trial):
    base = [False] * 16
    for active in (range(3, 9), range(3, 16), range(3, 15), range(5, 12), [3, 9, 10], range(1, 11)):
        flags = [t in active for t in range(16)]
        paired = flags[:3] + base[3:]
        assert not trial.response(flags, paired, 2, 10)["response_ok"]


def test_affected_window_cannot_be_hidden_by_daily_success(trial):
    days = [
        dict(
            policy=p,
            seed=s,
            day_pct=85,
            window_pct=82 if p == "selective" else 85,
            moves=0,
            unavailable_h=0,
            entries=0,
            reactive_slots=0,
        )
        for p in trial.POLICIES
        for s in trial.SEEDS
    ]
    tiers = [
        dict(policy=p, scope=scope, pool=t, attainment_pct=80)
        for p in trial.POLICIES
        for scope in ("day", "window")
        for t in trial.POOLS
    ]
    samples = [
        dict(
            policy=d["policy"],
            active_at_start=0,
            detect_slots=1,
            raw_early=1,
            coincident=0,
            window_active=15,
            enough_coverage=1,
            response_ok=1,
        )
        for d in days
    ]
    row = next(
        r
        for r in trial.summarize("interactive_one", days, tiers, samples)
        if r["policy"] == "selective"
    )
    assert row["day_vs_reactive_pp"] == 0 and row["vs_reactive_pp"] == -3
    assert row["response_pass"] and not row["service_pass"]
