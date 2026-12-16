"""Phase 18E detector timing, paired false alarms and adoption thresholds."""

from pathlib import Path

import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import tier_errors

    return tier_errors


def test_consecutive_observations_not_magnitude(trial):
    detector = trial.TierDetector()
    base = (2, 2, 2, 2)
    for t, y in enumerate([4, 1, 3, 2, 3, 3, 4, 4, 2, 2]):
        detector.observe(t, base, (y, 2, 2, 2))
        assert detector.lengths[0] == [1, 1, 1, 0, 1, 2, 3, 4, 0, 0][t]
        assert detector.totals[0] == [2, -1, 1, 0, 1, 2, 4, 6, 0, 0][t]
        assert detector.reactive == (5 <= t < 9)


def test_immediate_recovery_and_independent_negative_runs(trial):
    d = trial.TierDetector()
    base = (2, 2, 2, 2)
    d.observe(0, base, (4, 1, 2, 2))
    assert d.reactive and d.error == 0.75
    d.observe(1, base, (2, 2, 1, 2))
    assert d.streak == 1
    for t in range(2, 12):
        d.observe(t, base, (2, 2, 1, 2))
        assert d.reactive and d.streak == 0 and d.error == 0.25
        assert d.totals == (0, 0, -t, 0)
    for invalid in [11, 13]:
        with pytest.raises(ValueError, match="observation"):
            d.observe(invalid, base, base)
    assert d.totals == (0, 0, -11, 0)
    d.observe(12, base, (2, 2, 3, 2))
    assert d.totals == (0, 0, 1, 0)
    d.observe(13, base, base)
    assert not d.reactive


def test_tiers_do_not_share_evidence(trial):
    d = trial.TierDetector()
    base = (2,) * 4
    for t in range(20):
        d.observe(t, base, (3, 2, 2, 2) if t % 2 else (2, 2, 1, 2))
        assert not d.reactive
    d.observe(20, base, (3, 1, 2, 2))
    assert d.reactive and d.totals == (2, -1, 0, 0)
    d.observe(21, base, (2, 1, 2, 2))
    assert d.reactive and d.totals == (0, -2, 0, 0)


def test_persistence_never_looks_ahead(trial):
    from hybrid_report import audit, fleet_for, setup

    train, _ = setup()
    fleet = fleet_for({})
    base = [(2,) * 4] * 96
    history = base * 3

    def steps(actual):
        result = list(trial.plan(fleet, history, actual, train, trial.CANDIDATE))
        audit(fleet, trial.static_plan(history, train, fleet)[0], result)
        return result

    normal = steps(base)
    for level in (1, 3):
        actual = base.copy()
        actual[4:20] = [(level, 2, 2, 2)] * 16
        changed = steps(actual)
        assert changed[:5] == normal[:5]
        assert [i for i, s in enumerate(changed) if s.reactive] == list(range(6, 22))
        assert changed[6].totals[0] == 2 * (level - 2)
    assert steps(base[:-1] + [(4, 1, 2, 2)]) == normal


@pytest.mark.parametrize("name,pattern", [("alternating", [1, -1]), ("spikes", [1, 0, 0, 0])])
def test_controlled_probe_and_observable_decisions(trial, name, pattern):
    history, flat = trial.demand_pair(18501, "flat")
    other, altered = trial.demand_pair(18501, name)
    assert history == other
    assert altered[:48] == flat[:48] and altered[60:] == flat[60:]
    for t in range(48, 60):
        assert all(history[t + 96 * i][0] == 2 for i in range(3))
        assert flat[t][0] == 2 and altered[t][0] == 2 + pattern[(t - 48) % len(pattern)]
        assert altered[t][1:] == flat[t][1:]
    baseline = [t in (49, 56, 61) for t in range(96)]
    changed = [t in (49, 60, 61) for t in range(96)]
    assert trial.probe(changed, baseline) == dict(
        entries=2, flat_entries=2, unique_entries=1, displaced_entries=1, active=2, flat_active=2
    )


def test_both_switching_limits_inclusive_and_independent(trial):
    import tier_errors_report as report

    days = [
        dict(
            scenario="recurring",
            seed=seed,
            policy=p,
            entries=3 if i < 4 else 2,
            reactive_slots=6 if i < 16 else 4,
        )
        for p in report.POLICIES
        for i, seed in enumerate(report.SEEDS)
    ]
    summary = [
        dict(
            scenario=name,
            policy=p,
            service_pass=1,
            response_pass=int(name in report.PRIMARY),
            recovery_days=30,
        )
        for p in report.POLICIES
        for name in report.CASES
    ]

    def candidate():
        return next(r for r in report.verdicts(days, summary) if r["primary"])

    row = candidate()
    assert row["overall_pass"] and row["quiet_days"] == 36 and row["reactive_slots"] == 192
    group = [d for d in days if d["policy"] == trial.CANDIDATE]
    group[0]["reactive_slots"] += 1
    row = candidate()
    assert row["count_pass"] and not row["time_pass"] and not row["overall_pass"]
    group[0]["reactive_slots"] -= 1
    group[4]["entries"] += 1
    row = candidate()
    assert row["time_pass"] and not row["count_pass"] and not row["overall_pass"]
    group[4]["entries"] -= 1
    target = next(r for r in summary if r["policy"] == trial.CANDIDATE and r["scenario"] == "mix")
    target["response_pass"] = 0
    row = candidate()
    assert row["prior_controls_pass"] and row["response_cases"] == 5 and not row["overall_pass"]


def test_service_protects_each_tier_even_if_window_score_passes(trial):
    import tier_errors_report as report

    days = [
        dict(
            policy=p,
            seed=seed,
            day_pct=90,
            window_pct=80,
            moves=0,
            unavailable_h=0,
            reactive_slots=0,
            entries=0,
            exits=0,
            recovered=None,
        )
        for p in report.POLICIES
        for seed in report.SEEDS
    ]
    tiers = [
        dict(scope="window", policy=p, pool=k, attainment_pct=80)
        for p in report.POLICIES
        for k in trial.POOLS
    ]
    events = [
        dict(
            policy=d["policy"],
            active_at_start=0,
            detect_slots=2,
            raw_early=1,
            coincident=0,
            window_active=14,
            enough_coverage=1,
            active_last=1,
            response_ok=1,
        )
        for d in days
    ]
    urgent = next(t for t in tiers if t["policy"] == trial.CANDIDATE and t["pool"] == "urgent")

    def candidate():
        return next(
            r
            for r in report.summarize("urgent_one", days, tiers, events)
            if r["policy"] == trial.CANDIDATE
        )

    urgent["attainment_pct"] = 78
    assert candidate()["service_pass"]
    urgent["attainment_pct"] = 77.999
    row = candidate()
    assert row["response_pass"] and row["retained_days"] == 40 and not row["service_pass"]


def test_flat_control_may_match_only_same_seed_with_different_history(trial):
    from tier_errors_report import TrialDays

    inventory = TrialDays(set())
    seed = 18501
    history, recurring = trial.demand_pair(seed, "recurring")
    flat_history, flat = trial.demand_pair(seed, "flat")
    assert recurring == flat and history != flat_history
    inventory.register("recurring", seed, history, recurring)
    with pytest.raises(ValueError, match="Repeated"):
        inventory.register("flat", seed, history, flat)
    with pytest.raises(ValueError, match="Unrelated"):
        inventory.register("flat", seed + 1, flat_history, flat)
    with pytest.raises(ValueError, match="Unrelated"):
        inventory.register("alternating", seed, flat_history, flat)
    _, digest = inventory.register("flat", seed, flat_history, flat)
    assert len(inventory.pairs) == 2 and len(inventory.offers) == 1
    with pytest.raises(ValueError, match="Repeated"):
        TrialDays({digest}).register("recurring", seed, history, recurring)
