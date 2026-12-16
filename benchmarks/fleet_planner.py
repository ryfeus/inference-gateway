"""Finite-horizon capacity planning for two models with two service tiers each."""

from collections import Counter
from dataclasses import dataclass
from functools import cache
from statistics import mean, median
from typing import NamedTuple

from fleet_calibration import need
from planning_workloads import PLAN, POOLS, SLOTS, layouts

POLICIES = (
    "static",
    "reactive",
    "forecast_model",
    "forecast_tiers",
    "fixed_models",
    "forecast_joint",
    "oracle",
)
WEIGHTS = PLAN["weights"]


def forecast(history, horizon, seasonal):
    """The first prediction covers the interval about to start."""
    need(
        len(history) >= SLOTS * PLAN["history_days"] and 0 < horizon <= PLAN["lookahead"],
        "Invalid forecast window",
    )
    if not seasonal:
        return (history[-1],) * horizon
    days = range(1, PLAN["history_days"] + 1)
    return tuple(
        tuple(median(history[lead - day * SLOTS][i] for day in days) for i in range(len(POOLS)))
        for lead in range(horizon)
    )


@dataclass(frozen=True)
class State:
    gen: int
    # Signed pending arrivals at the next, second, ... boundaries. Positive goes to gen.
    pending: tuple[int, ...]


@dataclass(frozen=True)
class Fleet:
    size: int
    delay: int

    def __post_init__(self):
        need(
            type(self.size) is int
            and 4 <= self.size <= PLAN["workers"]
            and type(self.delay) is int
            and self.delay >= 0,
            "Invalid capacity",
        )

    def start(self, gen):
        state = State(gen, (0,) * max(0, self.delay - 1))
        self.ready(state)
        return state

    def ready(self, state):
        need(
            len(state.pending) == max(0, self.delay - 1)
            and all(v in (-1, 0, 1) for v in state.pending),
            "Invalid move pipeline",
        )
        dec = self.size - state.gen - sum(map(abs, state.pending))
        need(min(state.gen, dec) >= 2, "Tier floor violated")
        return state.gen, dec

    def move(self, state, delta):
        """Apply one boundary action. Return this interval's supply and the next state."""
        need(delta in (-1, 0, 1), "Only one move per boundary")
        g, d = self.ready(state)
        if not self.delay:
            ns = State(g + delta, ())
            return self.ready(ns), ns
        g += min(delta, 0)
        d -= max(delta, 0)
        need(min(g, d) >= 2, "Tier floor violated")
        pipeline = state.pending + (delta,)
        need(g + d + sum(map(abs, pipeline)) == self.size, "Supply mismatch")
        ns = State(g + max(pipeline[0], 0), pipeline[1:])
        self.ready(ns)
        return (g, d), ns


class Choice(NamedTuple):
    score: float
    layout: tuple[tuple[int, int], ...]


def menu(rates, mode="joint"):
    """For each model distribute available workers between tiers and role splits."""
    need(mode in ("joint", "tiers", "model"), "Unknown planner")

    @cache
    def pool(index, level, count):
        # Allow unused workers. More replicas can disrupt locality and batching.
        options = ((n, k) for n, k in layouts(count) if not k or mode == "joint")

        def rank(option):
            n, k = option
            return rates[index, level, n, k], -int(bool(k)), n, -k

        n, k = max(options, key=rank)
        return Choice(WEIGHTS[index] * rates[index, level, n, k], ((n, k),))

    @cache
    def model(index, levels, count):
        sizes = range(1, count) if mode != "model" else [(count + 1) // 2]
        choices = []
        for size in sizes:
            a = pool(index, levels[0], size)
            b = pool(index + 1, levels[1], count - size)
            choices.append(Choice(a.score + b.score, a.layout + b.layout))
        return max(choices, key=lambda c: (c.score, sum(n for n, _ in c.layout), c.layout[0][0]))

    @cache
    def choose(levels, ready):
        a = model(0, levels[:2], ready[0])
        b = model(2, levels[2:], ready[1])
        return Choice((a.score + b.score) / sum(WEIGHTS), a.layout + b.layout)

    return choose


def static_plan(history, rates, fleet):
    """Optimize a single layout on historical demand and calibration service."""
    expected = {}
    for i in range(4):
        counts = Counter(row[i] for row in history)
        for n, k in layouts(fleet.size - 3):
            expected[i, 0, n, k] = sum(
                rates[i, level, n, k] * c for level, c in counts.items()
            ) / len(history)
    choose = menu(expected)

    def rank(g):
        return choose((0,) * 4, (g, fleet.size - g)).score, -abs(2 * g - fleet.size)

    g = max(range(2, fleet.size - 1), key=rank)
    return fleet.start(g), choose((0,) * 4, (g, fleet.size - g)).layout


def optimize(fleet, state, predicted, choose):
    """Exact dynamic program on the supplied horizon. Prefer fewer moves on ties."""
    need(predicted, "Missing forecast")
    steps = {}

    @cache
    def value(t, s):
        if t == len(predicted):
            return 0.0, 0
        best = None
        g, d = fleet.ready(s)
        for delta in (0, -1, 1):
            if delta and (t + fleet.delay >= len(predicted) or g + delta < 2 or d - delta < 2):
                continue
            ready, after = fleet.move(s, delta)
            plan = choose(predicted[t], ready)
            future, negative_moves = value(t + 1, after)
            objective = plan.score + future, negative_moves - abs(delta)
            if best is None or objective > best:
                best = objective
                steps[t, s] = delta, plan.layout, after
        return best

    value(0, state)
    result = []
    for t in range(len(predicted)):
        delta, layout, state = steps[t, state]
        result.append((delta, layout))
    value.cache_clear()
    return result


def replay(fleet, history, actual, train, observed, policy):
    need(policy in POLICIES and len(actual) == SLOTS, "Unknown policy or horizon")
    state, fixed = static_plan(history, train, fleet)
    mode = {"forecast_model": "model", "forecast_tiers": "tiers"}.get(policy, "joint")
    choose = menu(observed if policy == "oracle" else train, mode)
    if policy == "oracle":
        offline = optimize(fleet, state, actual, choose)
    past = list(history)
    for t, levels in enumerate(actual):
        horizon = min(PLAN["lookahead"], len(actual) - t)
        if policy == "oracle":
            delta, layout = offline[t]
        elif policy == "static":
            delta, layout = 0, fixed
        else:
            predicted = forecast(past, horizon, policy != "reactive")
            if policy == "fixed_models":
                delta, layout = 0, choose(predicted[0], fleet.ready(state)).layout
            else:
                delta, layout = optimize(fleet, state, predicted, choose)[0]
        ready, state = fleet.move(state, delta)
        need(
            len(layout) == 4
            and all(0 <= k < n for n, k in layout)
            and all(
                sum(n for n, _ in layout[2 * i : 2 * i + 2]) <= limit
                for i, limit in enumerate(ready)
            ),
            "Invalid placement",
        )
        yield ready, delta, layout
        past.append(levels)
    need(not any(state.pending), "Unfinished move")


def rates_for(rows):
    grouped = {}
    for row in rows:
        key = POOLS.index(row["pool"]), row["level"], row["workers"], row["split"]
        grouped.setdefault(key, []).append(row["wins"] / row["offered"])
    return {key: mean(values) for key, values in grouped.items()}
