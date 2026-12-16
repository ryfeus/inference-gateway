"""Offline calibration, held-out predictions and invariants of the historical simulator."""

from dataclasses import replace
from pathlib import Path
from statistics import median

import pytest


@pytest.fixture
def lab(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import l4_profile as lab

    return (
        lab,
        lab.Curves(),
        lab.rows(lab.LIVE / "generation.csv"),
        lab.rows(lab.LIVE / "moves.csv"),
    )


def test_fold_excludes_entire_host_and_never_fits_wins(lab):
    module, base, records, moves = lab
    expected = module.calibrate(base, records, moves, holdout=1)
    # Poison every timing on the excluded host, and remove every outcome label.
    for r in records:
        del r["won"]
        if r["rep"] == "1":
            r["ttft_ms"] = r["finish_ms"] = r["completion_ms"] = "nan"
    moves[1]["to_generation_s"] = "3600"
    assert module.calibrate(base, records, moves, holdout=1) == expected
    assert expected.move_slots == 1 and expected.switch_ms["gen"] < 216000
    with pytest.raises(ValueError, match="trace"):
        module.calibrate(base, records, moves, holdout=0)


def test_missing_duplicate_mismatched_and_nonfinite_inputs(lab):
    module, base, records, moves = lab
    for invalid in (
        records[:-1],
        records + [records[0]],
        [records[1], *records[1:]],
        [dict(records[0], sha="other"), *records[1:]],
    ):
        with pytest.raises(ValueError, match="burst|trace"):
            module.calibrate(base, invalid, moves)
    for invalid in (
        moves[:-1],
        [moves[0], moves[0], moves[2]],
        [dict(moves[0], to_decider_s="inf"), *moves[1:]],
    ):
        with pytest.raises(ValueError, match="move"):
            module.calibrate(base, records, invalid)
    moves[0]["to_decider_s"] = "900.01"
    assert module.calibrate(base, records, moves).move_slots == 2


def test_staged_switches_use_destination_for_placement_and_service(lab):
    from fleet_sim import Job, Offer

    module, base, records, moves = lab
    profile = module.calibrate(base, records, moves)
    assert profile.switch_ms == {"gen": 213222, "dec": 22789}
    first = Offer("q", 0, "dec", "urgent", "key", 1037)
    gen = Offer("g", 1000, "gen", "routing", "p", 4096, shared=3072, output=10)
    again = replace(first, uid="b", at=220000)
    sim = module.StagedSimulation(base, ["dec"], profile.switch_ms)
    w = sim.workers[0]
    fixed = module.Simulation(base, ["dec"], switch_ms=0)
    assert sim.cost(Job(gen), w) - fixed.cost(Job(gen), w) == pytest.approx(213222)
    sim.run([first, gen, again])
    assert w.stats["switches"] == 2
    assert sim.jobs["g"].start == 214222 and sim.jobs["b"].start == 242789
    assert sim.jobs["b"].hit == "miss"
    assert sim.last == pytest.approx(242789 + base.encode(1037) + base.query(1037, 1))
    with pytest.raises(ValueError, match="switch"):
        module.StagedSimulation(base, ["dec"], {"gen": 100})


def test_profile_scope_budget_and_deadlines(lab):
    module, base, records, moves = lab
    profile = module.calibrate(base, records, moves)
    offers = module.burst(base, "interactive", 1, 0, False)
    old = module.Simulation(base, ["gen"]).run(offers)
    cold = profile.simulate(base, offers, "cold")
    retained = profile.simulate(base, offers, "retained")
    assert retained.last < cold.last < old.last
    assert module.Simulation(base, ["gen"]).run(offers).last == old.last
    assert all(j.won for j in retained.jobs.values())
    for sim in (retained, cold):
        w = sim.workers[0]
        assert 0 < w.gpu.peak <= w.gpu.limit
        assert w.stats["busy_ms"] == pytest.approx(sim.last)
    changed = [replace(offers[0], first_due=1), replace(offers[1], due=5), *offers[2:]]
    sim = profile.simulate(base, changed, "retained")
    assert sum(j.won for j in sim.jobs.values()) == 6 and sim.last == retained.last
    with pytest.raises(ValueError, match="pair"):
        profile.simulate(base, [replace(offers[0], at=1), *offers[1:]], "cold")
    with pytest.raises(ValueError, match="burst"):
        profile.simulate(base, offers[:2], "cold")
    with pytest.raises(ValueError, match="state"):
        profile.simulate(base, offers, "unknown")


def test_retraining_preserves_unmeasured_cells(lab):
    module, base, records, moves = lab
    rates = {(0, 3, 1, 0): 0.4, (0, 1, 2, 1): 0.75, (2, 1, 1, 0): 0.2}
    profile = module.calibrate(base, records, moves, holdout=0)
    updated = profile.training_rates(base, "cold", rates)
    assert updated.keys() - rates.keys() == {(0, 1, 1, 0), (0, 2, 1, 0)}
    assert all(updated[k] == v for k, v in rates.items())
    assert 0 < updated[0, 2, 1, 0] < 1


def test_host_replay_and_decision_controls(lab, tmp_path):
    from l4_report import replay

    module, *_ = lab
    replay(tmp_path)
    service = module.rows(tmp_path / "service.csv", kind="all")
    assert [(int(r["old_wins"]), int(r["wins"]), int(r["measured_wins"])) for r in service] == [
        (22, 22, 24),
        (22, 24, 24),
        (12, 31, 33),
        (12, 47, 46),
    ]
    assert len(module.rows(tmp_path / "offers.csv")) == 144
    ties = module.rows(tmp_path / "decision-errors.csv", condition="tie")
    assert len(ties) == 18 and len(module.rows(tmp_path / "decision-errors.csv")) == 72
    assert median(float(r["scheduled_ape"]) for r in ties) == pytest.approx(29.56494, abs=1e-5)
    assert median(float(r["lag_ape"]) for r in ties) == pytest.approx(24.50535, abs=1e-5)
    assert max(float(r["lag_ape"]) for r in ties) > 100
    plans = module.rows(tmp_path / "planner" / "policies.csv", policy="reactive")
    assert len(plans) == 4 and all(r["move_slots"] == "1" for r in plans)
    assert [(r["scenario"], r["variant"]) for r in plans if r["forecast_pass"] == "1"] == [
        ("recurring", "retained")
    ]
