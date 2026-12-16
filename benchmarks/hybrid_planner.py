"""Phase 18B. Select the demand input to the unchanged Phase 18 optimizer."""

import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from fleet_calibration import need
from fleet_planner import forecast, menu, optimize, replay, static_plan
from planning_workloads import PLAN, POOLS, SLOTS, demand

SPEC = Path("experiments/hybrid-planning.json")
CONFIG = json.loads(SPEC.read_bytes())
CONTROLS = ("static", "reactive", "forecast_joint")


class Detector:
    """Use completed observations only, including while serving in reactive mode."""

    def __init__(self, window, high, low, clear):
        need(window >= 1 and clear >= 1 and 0 <= low <= high, "Invalid thresholds")
        self.errors = deque(maxlen=window)
        self.high, self.low, self.clear = high, low, clear
        self.slot = self.streak = 0
        self.reactive = False

    @property
    def error(self):
        if len(self.errors) == self.errors.maxlen:
            return sum(self.errors) / (len(POOLS) * len(self.errors))
        return None

    def observe(self, slot, seasonal, actual):
        need(slot == self.slot, "Duplicate or missing observation")
        need(
            len(seasonal) == len(actual) == len(POOLS)
            and all(v in PLAN["levels"] for v in (*seasonal, *actual)),
            "Invalid demand",
        )
        self.errors.append(sum(abs(s - a) for s, a in zip(seasonal, actual, strict=True)))
        self.slot += 1
        error = self.error
        if error is None:
            return
        if error >= self.high:
            self.reactive = True
            self.streak = 0
        elif self.reactive:
            self.streak = self.streak + 1 if error <= self.low else 0
            if self.streak >= self.clear:
                self.reactive = False
                self.streak = 0


@dataclass(frozen=True)
class Step:
    ready: tuple[int, int]
    move: int
    layout: tuple[tuple[int, int], ...]
    reactive: bool
    error: float | None = None


def traces(seed, options):
    days = PLAN["history_days"]
    history = [row for day in range(days) for row in demand(seed, day)]
    actual = demand(seed, days)
    start, end = options.get("start", 0), options.get("end", SLOTS)
    need(0 <= start < end <= SLOTS, "Invalid disruption")
    changed = demand(seed, days, options.get("shift", 0), options.get("random_blocks", False))
    actual[start:end] = changed[start:end]
    return history, actual


def rollout(fleet, history, actual, train, policy):
    """Policies have no access to the held-out service costs."""
    need(len(actual) == SLOTS, "Incomplete day")
    if policy in CONTROLS:
        for ready, move, layout in replay(fleet, history, actual, train, {}, policy):
            yield Step(ready, move, layout, policy == "reactive")
        return
    need(policy in CONFIG["rules"], "Unknown hybrid rule")
    detector = Detector(**CONFIG["rules"][policy])
    state, _ = static_plan(history, train, fleet)
    choose = menu(train)
    past = list(history)
    for t in range(SLOTS):
        horizon = min(PLAN["lookahead"], SLOTS - t)
        seasonal = forecast(past, horizon, True)
        predicted = forecast(past, horizon, False) if detector.reactive else seasonal
        move, layout = optimize(fleet, state, predicted, choose)[0]
        ready, state = fleet.move(state, move)
        yield Step(ready, move, layout, detector.reactive, detector.error)
        # This observation is available only after the decision has been issued.
        detector.observe(t, seasonal[0], actual[t])
        past.append(actual[t])
    need(not any(state.pending), "Incomplete model switch")


def transitions(steps, options):
    """Count only active decisions. A final unseen observation cannot trigger a move."""
    flags = [s.reactive for s in steps]
    entries = [i for i in range(1, len(flags)) if flags[i] and not flags[i - 1]]
    exits = [i for i in range(1, len(flags)) if not flags[i] and flags[i - 1]]
    start, end = options.get("start", 0), options.get("end", len(flags))
    entry = next((i - start for i in entries if start < i < end), None)
    recovery = None
    if entry is not None and flags[end - 1]:
        recovery = next((i - end for i in exits if i >= end), None)
    return dict(
        reactive_slots=sum(flags),
        entries=len(entries),
        exits=len(exits),
        detect_slots=entry,
        recover_slots=recovery,
    )
