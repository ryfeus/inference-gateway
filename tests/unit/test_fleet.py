"""CPU-only checks of the event clock, cache protection and comparison denominators."""

from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture
def fleet(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import fleet_sim
    from fleet_calibration import Curves

    return fleet_sim, Curves()


def test_byte_budget_preserves_active_objects(fleet):
    sim, _ = fleet
    c = sim.Cache(10)
    assert c.put("a", 6) == []
    assert c.put("b", 4) == []
    assert c.put("c", 5, {"a"}) is None
    assert c.used == 10 and list(c.items) == ["a", "b"]
    assert c.put("b", 4, {"a"}, reserve=1) is None
    assert c.put("c", 4, {"a"}) == [("b", 4)]
    assert c.evictions == 1 and c.peak == 10


def test_immutable_state_restore_and_version_change(fleet):
    sim, fit = fleet
    a = sim.Offer("a", 0, "dec", "urgent", "v1", 1037)
    b = replace(a, uid="b", key="v2", at=1000)
    c = replace(a, uid="c", at=2000)
    s = sim.Simulation(fit, ["dec"], frozen_mib=20).run([a, b, c])
    w = s.workers[0]
    assert [j.hit for j in s.jobs.values()] == ["miss", "miss", "cpu"]
    assert w.stats["encodes"] == 2 and w.stats["restore_ms"] > 0 and w.stats["offload_ms"] > 0
    assert w.gpu.used <= w.gpu.limit and w.cpu.used <= w.cpu.limit
    assert s.jobs["c"].finish - 2000 < s.jobs["a"].finish


def test_cancelled_batch_and_queue_rejection_keep_denominator(fleet):
    from fleet_report import summary

    sim, fit = fleet
    a = sim.Offer("a", 0, "dec", "regular", "same", 1037, due=500)
    b = replace(a, uid="b", withdraw=15)
    c = replace(a, uid="c")
    s = sim.Simulation(fit, ["dec"], queue_limit=2).run([a, b, c])
    assert s.jobs["a"].batch == 2 and s.jobs["b"].status == "withdrawn"
    assert s.jobs["a"].finish == s.jobs["b"].finish
    stats, _ = summary(s, "dec")
    assert stats["attainment"] == 1 / 3 and stats["rejected"] == stats["withdrawn"] == 1
    assert s.workers[0].stats["encodes"] == 1
    assert s.last == pytest.approx(fit.encode(1037) + fit.query(1037, 2) + 4)


def test_priority_cannot_interrupt_cold_registration(fleet):
    sim, fit = fleet
    cold = sim.Offer("fill", 0, "dec", "cold", "other", 4109)
    q = sim.Offer("q", 1, "dec", "urgent", "ready", 1037, due=500)
    s = sim.Simulation(fit, ["dec"], policy="priority").run([cold, q], seed=[q.obj])
    assert s.jobs["q"].status == "expired" and s.jobs["q"].start is None
    assert s.last == fit.encode(4109)
    with pytest.raises(ValueError, match="Duplicate"):
        sim.Simulation(fit, ["dec"]).run([cold, cold])


def test_generation_shares_steps_and_requires_both_deadlines(fleet):
    sim, fit = fleet
    a = sim.Offer("a", 0, "gen", "routing", "p", 4096, 10000, 10, 3072, 10)
    b = replace(a, uid="b", first_due=10000)
    s = sim.Simulation(fit, ["gen"]).run([a, b])
    x, y = s.jobs.values()
    assert not x.won and y.won and y.hit == "gpu"
    # The shared warm chunk also advances the first request by one token.
    assert y.first == pytest.approx(x.first + fit.prefill[4096, 3072])
    assert x.finish == pytest.approx(y.first + 8 * fit.step(2, 8192))
    assert y.finish > x.finish
    assert s.workers[0].gpu.peak == (4096 + 10 + 1024 + 10) * fit.kv_unit


def test_split_transfers_are_serial_and_charge_latency(fleet):
    sim, fit = fleet
    a = sim.Offer("a", 0, "gen", "routing", "p", 4096, shared=3072, output=10)
    b = replace(a, uid="b")
    s = sim.Simulation(fit, ["gen", "gen"], split=1, link_gbps=1).run([a, b])
    one = 4096 * fit.kv_unit * 8 / 1e6 + s.opt["link_latency_ms"]
    assert s.jobs["a"].transfer == pytest.approx(one)
    assert s.jobs["b"].transfer > one
    assert s.jobs["b"].finish > s.jobs["a"].first + 2 * one
    assert s.bytes == 2 * 4096 * fit.kv_unit


def test_model_change_invalidates_residency(fleet):
    sim, fit = fleet
    q = sim.Offer("q", 0, "dec", "urgent", "state", 1037)
    gen = sim.Offer("g", 400, "gen", "routing", "state", 4096, shared=3072, output=10)
    s = sim.Simulation(fit, ["dec"], switch_ms=100).run([q, gen, replace(q, uid="new", at=4000)])
    assert s.workers[0].stats["switches"] == 2
    assert s.jobs["new"].hit == "miss" and s.jobs["new"].start == 4100
    assert s.jobs["g"].start == 500


def test_paired_traces_and_reserved_single_worker_replays(fleet):
    from fleet_report import checks
    from fleet_workloads import decisions, generation, scenario, validate

    _, fit = fleet
    assert len(generation(0)) == 36
    assert len({r.obj for r in decisions(fit, "verification") if r.kind != "cold"}) == 12
    ordered = [scenario(fit, "dec", i)[0] for i in range(3)]
    assert all(len(t) == 412 and sum(r.kind == "cold" for r in t) == 28 for t in ordered)
    assert len({tuple(r.uid for r in t) for t in ordered}) == 3
    records = validate(fit)
    assert len(records) == 29 and len(checks(records)) == 7
    assert {r["case"] for r in records if r["track"] == "dec"} == {"handoff", "verification"}
    assert all(r["measured"] > 0 and r["simulated"] > 0 for r in records)


def test_replica_arrival_and_split_deadline(fleet):
    sim, fit = fleet
    q = sim.Offer("initial", 0, "dec", "urgent", "shared", 1037)
    second = replace(q, uid="again", at=400)
    s = sim.Simulation(fit, ["dec", "dec"], policy="replicate").run([q, second])
    assert s.replicas == 1 and s.bytes == 1037 * fit.state_unit
    assert s.last > s.jobs["again"].finish
    assert q.obj in s.workers[1].gpu.items
    # A transfer reaching its deadline before any question work cannot count.
    budget = fit.encode(1037) + s.opt["link_latency_ms"] + s.bytes * 8 / (25 * 1e6)
    q = replace(q, due=budget)
    split = sim.Simulation(fit, ["dec", "dec"], split=1).run([q])
    assert not split.jobs["initial"].won
    assert split.workers[1].stats["question_ms"] == 0


def test_causal_cache_under_pressure_waits_for_active_decode(fleet):
    sim, fit = fleet
    first = sim.Offer("first", 0, "gen", "routing", "v1", 4096, shared=3072, output=10)
    second = replace(first, uid="second", at=1000, key="v2")
    s = sim.Simulation(fit, ["gen"], causal_slots=5000).run([first, second])
    assert s.jobs["second"].start == s.jobs["first"].finish
    assert s.workers[0].gpu.evictions == 1
    assert s.workers[0].gpu.peak <= 5000 * fit.kv_unit
