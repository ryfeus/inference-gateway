"""Phase 18 CPU checks. No providers, models or external traces."""

from dataclasses import replace
from itertools import islice, product
from pathlib import Path

import pytest


@pytest.fixture
def planner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import fleet_planner

    return fleet_planner


def test_move_conservation_and_boundary_races(planner):
    f = planner.Fleet(8, 2)
    s = f.start(4)
    # Opposite moves in adjacent intervals leave two workers offline in the second.
    ready, s = f.move(s, 1)
    assert ready == (4, 3)
    ready, s = f.move(s, -1)
    assert ready == (3, 3)
    assert f.ready(s) == (4, 3)
    ready, s = f.move(s, 0)
    assert ready == (4, 3) and f.ready(s) == (4, 4)
    assert planner.Fleet(8, 0).move(planner.State(4, ()), 1)[0] == (5, 3)
    for invalid in (-2, 2):
        with pytest.raises(ValueError, match="one move"):
            f.move(s, invalid)
    with pytest.raises(ValueError, match="floor"):
        f.move(f.start(2), -1)
    with pytest.raises(ValueError, match="pipeline"):
        f.ready(planner.State(3, (1, 1)))


def test_forecast_and_plans_do_not_see_current_or_future_orders(planner):
    from planning_workloads import SLOTS, demand, layouts

    history = [r for day in range(3) for r in demand(1801, day)]
    actual = demand(1801, 3)
    changed = actual[:5] + [(4, 1, 1, 1)] * (SLOTS - 5)
    rates = {
        (i, lvl, n, k): min(1.0, n / lvl)
        for i in range(4)
        for lvl in range(1, 5)
        for n, k in layouts(5)
    }
    f = planner.Fleet(8, 2)
    for policy in set(planner.POLICIES) - {"oracle"}:
        a = planner.replay(f, history, actual, rates, rates, policy)
        b = planner.replay(f, history, changed, rates, {}, policy)
        assert list(islice(a, 6)) == list(islice(b, 6))
    assert planner.forecast(history, 4, False) == (history[-1],) * 4
    assert planner.forecast(history + actual[:5], 2, True) == tuple(
        tuple(sorted(history[i + day * SLOTS][pool] for day in range(3))[1] for pool in range(4))
        for i in (5, 6)
    )
    with pytest.raises(ValueError, match="forecast"):
        planner.forecast([], 4, True)


@pytest.mark.parametrize("delay", [0, 1, 2, 3])
def test_optimum_matches_exhaustive_moves_and_layouts(planner, delay):
    from planning_workloads import layouts

    f = planner.Fleet(6, delay)
    initial = f.start(3)
    rates = {
        (i, lvl, n, k): min(1.0, (n + 0.25 * (k > 0)) / lvl)
        for i in range(4)
        for lvl in range(1, 5)
        for n, k in layouts(3)
    }
    loads = [(1, 1, 1, 2), (1, 1, 1, 2), (3, 1, 1, 1), (3, 1, 1, 1)]
    choose = planner.menu(rates)
    plans = planner.optimize(f, initial, loads, choose)

    # Enumerate complete tier / role assignments independently of the menu.
    def utility(demand, layout):
        return sum(
            w * rates[i, demand[i], n, k]
            for i, ((n, k), w) in enumerate(zip(layout, planner.WEIGHTS, strict=True))
        ) / sum(planner.WEIGHTS)

    values = {}
    for moves in product((-1, 0, 1), repeat=len(loads)):
        state = initial
        score = 0
        for t, delta in enumerate(moves):
            try:
                (gen, dec), state = f.move(state, delta)
            except ValueError:
                break
            key = t, gen, dec
            if key not in values:
                values[key] = max(
                    utility(loads[t], layout)
                    for layout in product(layouts(3), repeat=4)
                    if layout[0][0] + layout[1][0] <= gen and layout[2][0] + layout[3][0] <= dec
                )
            score += values[key]
        else:
            if not any(state.pending):
                assert (
                    score
                    <= sum(utility(d, layout) for d, (_, layout) in zip(loads, plans, strict=True))
                    + 1e-9
                )
    state = initial
    for t, (delta, layout) in enumerate(plans):
        ready, state = f.move(state, delta)
        assert utility(loads[t], layout) == pytest.approx(values[t, *ready])
    assert not any(state.pending)


def test_ties_and_unrecoverable_moves_stay_put(planner):
    f = planner.Fleet(6, 2)

    def choose(levels, ready):
        return planner.Choice(ready[0] * levels[0], ())

    assert [d for d, _ in planner.optimize(f, f.start(3), [(0,)] * 4, choose)] == [0] * 4
    assert [d for d, _ in planner.optimize(f, f.start(3), [(1,)] * 2, choose)] == [0, 0]
    assert [d for d, _ in planner.optimize(f, f.start(3), [(1,)] * 3, choose)] == [1, 0, 0]


def test_rejected_withdrawn_and_incorrect_stay_in_denominator(planner):
    from fleet_calibration import Curves
    from fleet_sim import Offer
    from planning_workloads import evaluate

    fit = Curves()
    one = Offer("0", 0, "dec", "urgent", "same", 1037, due=1000, correct=False)
    jobs = [one, replace(one, uid="1", correct=True, withdraw=1)]
    jobs.extend(replace(one, uid=str(i), correct=True) for i in range(2, 16))
    row, _ = evaluate(fit, jobs, 1, 0, 45, 1, 25)
    assert row["offered"] == 16 and row["rejected"] == 4 and row["withdrawn"] == 1
    assert row["wins"] == row["completed"] - 1
    with pytest.raises(ValueError, match="Duplicate"):
        evaluate(fit, [one, one], 1, 0, 45, 1, 25)
    with pytest.raises(ValueError, match="exceeds window"):
        evaluate(fit, [one], 1, 0, 0.001, 1, 25)


def test_acceptance_requires_paired_improvement_and_protected_tiers(planner, monkeypatch):
    import planning_report as report

    monkeypatch.setitem(report.PLAN, "scenarios", {"test": {}})
    runs, tiers = [], []
    for i, seed in enumerate(report.PLAN["seeds"]):
        for policy in planner.POLICIES:
            score = 90 if policy in ("forecast_joint", "oracle") else 80
            if (i == 0 and policy == "static") or (i == 1 and policy == "reactive"):
                score = 89
            runs.append(dict(policy=policy, scenario="test", seed=seed, score_pct=score))
            for pool in ("urgent", "interactive"):
                tiers.append(
                    dict(policy=policy, scenario="test", seed=seed, pool=pool, wins=80, offered=100)
                )
    result = report.compare(runs, tiers)[0]
    assert result["wins_vs_both"] == 1 and not result["threshold_met"]
    next(r for r in runs if r["policy"] == "static")["score_pct"] = 88
    assert report.compare(runs, tiers)[0]["threshold_met"]
    next(r for r in tiers if r["policy"] == "forecast_joint")["wins"] = 70
    assert not report.compare(runs, tiers)[0]["threshold_met"]
