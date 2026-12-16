"""Phase 18B. Observe demand after the decision and preserve pending moves."""

from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture
def hybrid(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import hybrid_planner

    return hybrid_planner


BASE = (1,) * 4
HIGH = (3, 1, 1, 1)
LOW = (2, 1, 1, 1)


def test_detector_requires_full_window_and_consecutive_recovery(hybrid):
    detector = hybrid.Detector(**hybrid.CONFIG["rules"]["hybrid"])
    for t, row in enumerate([HIGH, HIGH, LOW, LOW]):
        detector.observe(t, BASE, row)
        if t == 0:
            assert detector.error is None and not detector.reactive
        if t == 1:
            assert detector.error == 0.5 and detector.reactive
    assert detector.error == 0.25 and detector.streak == 1 and detector.reactive
    detector.observe(4, BASE, HIGH)
    assert detector.error == 0.375 and detector.streak == 0
    for t in range(5, 8):
        detector.observe(t, BASE, LOW)
        assert detector.reactive == (t < 7)


def test_observations_reject_duplicate_gap_and_invalid_levels_atomically(hybrid):
    detector = hybrid.Detector(**hybrid.CONFIG["rules"]["single_threshold"])
    detector.observe(0, BASE, HIGH)
    for t, row in ((0, LOW), (2, LOW), (1, (5,) * 4), (1, LOW[:3])):
        with pytest.raises(ValueError):
            detector.observe(t, BASE, row)
        assert detector.slot == 1 and detector.error is None
    detector.observe(1, BASE, HIGH)
    detector.observe(2, BASE, HIGH)
    assert detector.reactive
    detector.observe(3, BASE, LOW)
    assert not detector.reactive


def test_paired_days_share_only_past_observations(hybrid):
    from hybrid_report import fleet_for, setup

    train, _ = setup()
    history, regular = hybrid.traces(18201, {})
    opts = hybrid.CONFIG["scenarios"]["temporary"]
    prior, disrupted = hybrid.traces(18201, opts)
    start, end = opts["start"], opts["end"]
    assert prior == history and regular[:start] == disrupted[:start]
    assert regular[start:end] != disrupted[start:end] and regular[end:] == disrupted[end:]
    fleet = fleet_for(opts)

    def plan(rows, policy):
        return list(hybrid.rollout(fleet, history, rows, train, policy))

    for policy in hybrid.CONFIG["rules"]:
        a, b = plan(regular, policy), plan(disrupted, policy)
        assert a[: start + 1] == b[: start + 1]
        assert a[start + 1 : end] != b[start + 1 : end]
        assert b == plan(disrupted, policy)


def test_move_survives_fallback_and_audit_rejects_early_arrival(hybrid, monkeypatch):
    from hybrid_report import Fleet, audit

    fleet = Fleet(8, 2)
    initial = fleet.start(4)
    monkeypatch.setattr(hybrid, "static_plan", lambda *_: (initial, None))
    inputs = []

    def dispatch(fleet, state, predicted, choose):
        inputs.append(predicted)
        return [(int(len(inputs) == 2), ((1, 0),) * 4)]

    monkeypatch.setattr(hybrid, "optimize", dispatch)
    history = [BASE] * (hybrid.PLAN["history_days"] * hybrid.SLOTS)
    actual = [HIGH] * 2 + [BASE] * (hybrid.SLOTS - 2)
    steps = list(hybrid.rollout(fleet, history, actual, {}, "hybrid"))
    assert inputs[1] == (BASE,) * 4 and inputs[2] == (HIGH,) * 4
    assert [s.reactive for s in steps[:6]] == [False, False, True, True, False, False]
    assert [s.ready for s in steps[1:4]] == [(4, 3), (4, 3), (5, 3)]
    assert audit(fleet, initial, steps) == {"moves": 1, "unavailable_h": 0.5}
    steps[2] = replace(steps[2], ready=(5, 3))
    with pytest.raises(ValueError, match="worker budget"):
        audit(fleet, initial, steps)


def test_recovery_needs_a_new_entry_and_an_observed_exit(hybrid):
    def measure(flags):
        steps = [hybrid.Step((4, 4), 0, (), bool(f)) for f in flags]
        return hybrid.transitions(steps, {"start": 2, "end": 5})

    for flags in ([0, 1, 1, 1, 1, 0], [0, 0, 0, 0, 0, 1, 0]):
        assert measure(flags)["detect_slots"] is None
        assert measure(flags)["recover_slots"] is None
    assert measure([0, 0, 0, 1, 0, 0])["recover_slots"] is None
    assert measure([0, 0, 0, 1, 1, 1])["recover_slots"] is None
    ok = measure([0, 0, 0, 1, 1, 1, 0])
    assert ok["detect_slots"] == 1 and ok["recover_slots"] == 1


def test_protected_loss_can_override_paired_score_pass(hybrid):
    from hybrid_report import POLICIES, compare

    days = [
        dict(
            seed=seed,
            policy=p,
            score_pct=70 if p == "forecast_joint" else 75,
            detect_slots=None,
            recover_slots=None,
            moves=0,
            unavailable_h=0,
            reactive_slots=0,
            entries=0,
        )
        for p in POLICIES
        for seed in hybrid.CONFIG["seeds"]
    ]
    tiers = [dict(policy=p, pool=t, attainment_pct=90) for p in POLICIES for t in hybrid.POOLS]
    interactive = next(r for r in tiers if r["policy"] == "hybrid" and r["pool"] == "interactive")
    for rate, passing in ((88, 1), (87.99, 0)):
        interactive["attainment_pct"] = rate
        result = next(r for r in compare(days, tiers, "shift_6h") if r["policy"] == "hybrid")
        assert result["retained_days"] == 12 and result["score_pass"] == passing
