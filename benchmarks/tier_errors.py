"""Phase 18E. Keep signed evidence for each pool between seasonal forecast misses."""

import json
from dataclasses import dataclass
from pathlib import Path

from fleet_calibration import need
from fleet_planner import forecast, menu, optimize, static_plan
from hybrid_planner import CONFIG, Detector, Step, rollout, traces
from persistent_report import CHANGES, perturb
from planning_workloads import PLAN, POOLS, SLOTS
from switching import FAST, SCENARIOS, TEST, schedule

SPEC = Path("experiments/tier-errors.json")
DESIGN = json.loads(SPEC.read_bytes())
NOISE = DESIGN["noise"]
CANDIDATE = DESIGN["candidate"]
EMPTY = (0,) * len(POOLS)


class TierDetector(Detector):
    def __init__(self):
        super().__init__(**(CONFIG["rules"][FAST] | {"high": TEST["selective_high"]}))
        self.lengths = self.totals = EMPTY

    def observe(self, slot, seasonal, actual):
        # The selective detector validates the clock and applies its immediate and exit rules.
        super().observe(slot, seasonal, actual)
        lengths, totals = [], []
        for expected, offered, length, total in zip(
            seasonal, actual, self.lengths, self.totals, strict=True
        ):
            error = offered - expected
            continuation = error * total > 0
            lengths.append(length + 1 if continuation else int(error != 0))
            totals.append(total + error if continuation else error)
        self.lengths, self.totals = tuple(lengths), tuple(totals)
        if max(self.lengths) >= DESIGN["consecutive"]:
            # Even a 0.25 observation cannot count toward recovery during a run.
            self.reactive = True
            self.streak = 0


@dataclass(frozen=True)
class TierStep(Step):
    lengths: tuple[int, ...] = EMPTY
    totals: tuple[int, ...] = EMPTY


def plan(fleet, history, actual, train, policy):
    """Only past demand and the training table are visible to the optimizer."""
    if policy != CANDIDATE:
        original = rollout if policy in CONFIG["rules"] else schedule
        yield from original(fleet, history, actual, train, policy)
        return
    need(len(actual) == SLOTS, "Incomplete day")
    detector = TierDetector()
    state, _ = static_plan(history, train, fleet)
    choose = menu(train)
    past = list(history)
    for t in range(SLOTS):
        horizon = min(SLOTS - t, PLAN["lookahead"])
        seasonal = forecast(past, horizon, True)
        predicted = forecast(past, horizon, False) if detector.reactive else seasonal
        move, layout = optimize(fleet, state, predicted, choose)[0]
        ready, state = fleet.move(state, move)
        yield TierStep(
            ready,
            move,
            layout,
            detector.reactive,
            detector.error,
            detector.lengths,
            detector.totals,
        )
        detector.observe(t, seasonal[0], actual[t])
        past.append(actual[t])
    need(not any(state.pending), "Pending move at day end")


def demand_pair(seed, name):
    if name in CHANGES:
        history, base = traces(seed, {})
        return history, perturb(base, **CHANGES[name])
    if name not in NOISE["patterns"]:
        return traces(seed, SCENARIOS[name])
    history, actual = traces(seed, {})
    pattern = NOISE["patterns"][name]
    level = NOISE["interactive_level"]
    for t in range(NOISE["start"], NOISE["end"]):
        for day in range(PLAN["history_days"]):
            i = day * SLOTS + t
            history[i] = (level, *history[i][1:])
        offered = level + pattern[(t - NOISE["start"]) % len(pattern)]
        need(offered in PLAN["levels"], "Noise probe outside service table")
        actual[t] = (offered, *actual[t][1:])
    return history, actual


def probe(flags, baseline):
    """Count one decision after each probe observation, including the last."""
    start, end = NOISE["start"], NOISE["end"]
    need(
        len(flags) == len(baseline) == SLOTS and flags[: start + 1] == baseline[: start + 1],
        "Unpaired noise control",
    )
    window = range(start + 1, end + 1)

    def entries(values):
        return {t for t in window if values[t] and not values[t - 1]}

    actual, original = entries(flags), entries(baseline)
    return dict(
        entries=len(actual),
        flat_entries=len(original),
        unique_entries=len(actual - original),
        displaced_entries=len(original - actual),
        active=sum(flags[t] for t in window),
        flat_active=sum(baseline[t] for t in window),
    )
