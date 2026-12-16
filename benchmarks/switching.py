"""Phase 18C. Test a frozen one-interval detector and two independent diagnostics."""

import json
from pathlib import Path

from fleet_calibration import need
from fleet_planner import forecast, menu, optimize, static_plan
from hybrid_planner import CONFIG, CONTROLS, Detector, Step, rollout, transitions
from planning_workloads import PLAN, SLOTS

SPEC = Path("experiments/switching.json")
TEST = json.loads(SPEC.read_bytes())
FAST = TEST["candidate"]
POLICIES = (*CONTROLS, "hybrid", FAST, "capped", "selective")
SCENARIOS = {name: CONFIG["scenarios"][name] for name in TEST["scenarios"]} | TEST[
    "additional_shifts"
]


class EntryLimit:
    """Apply a daily admission limit only on the rising edge of the shadow signal."""

    def __init__(self, cap):
        self.cap = cap
        self.seen = 0
        self.previous = False

    def allow(self, signal):
        if signal and not self.previous:
            self.seen += 1
        self.previous = signal
        return signal and (self.cap is None or self.seen <= self.cap)


def schedule(fleet, history, actual, train, policy):
    if policy in (*CONTROLS, "hybrid", FAST):
        yield from rollout(fleet, history, actual, train, policy)
        return
    need(policy in ("capped", "selective") and len(actual) == SLOTS, "Invalid diagnostic")
    rule = CONFIG["rules"][FAST].copy()
    if policy == "selective":
        rule["high"] = TEST["selective_high"]
    detector = Detector(**rule)
    limit = EntryLimit(TEST["max_entries_per_day"] if policy == "capped" else None)
    state, _ = static_plan(history, train, fleet)
    choose = menu(train)
    past = list(history)
    for t in range(SLOTS):
        active = limit.allow(detector.reactive)
        horizon = min(PLAN["lookahead"], SLOTS - t)
        seasonal = forecast(past, horizon, True)
        predicted = forecast(past, horizon, False) if active else seasonal
        move, layout = optimize(fleet, state, predicted, choose)[0]
        ready, state = fleet.move(state, move)
        yield Step(ready, move, layout, active, detector.error)
        detector.observe(t, seasonal[0], actual[t])
        past.append(actual[t])
    need(not any(state.pending), "Unfinished model switch")


def count_events(steps, options, shadow=None):
    """Audit capped decisions against the frozen fast rule on the identical offers."""
    counts = transitions(steps, options)
    blocked = 0
    if shadow is not None:
        entries = transitions(shadow, options)["entries"]
        cap = TEST["max_entries_per_day"]
        blocked = max(0, entries - cap)
        need(counts["entries"] == min(entries, cap), "Wrong entry budget")
        n = 0
        for t, (step, original) in enumerate(zip(steps, shadow, strict=True)):
            if original.reactive and (not t or not shadow[t - 1].reactive):
                n += 1
            need(step.error == original.error, "Shadow error changed")
            if n <= cap:
                need(step == original, "Changed before cap bound")
            else:
                need(not step.reactive, "Reentered after budget exhausted")
    start = options.get("start")
    return dict(
        **counts,
        suppressed=blocked,
        active_at_start=int(steps[start].reactive) if start is not None else None,
    )


def switching_limits(rows):
    """This criterion applies only to stable recurring days, with no injected shocks."""
    seeds = [r["seed"] for r in rows]
    need(sorted(seeds) == sorted(TEST["seeds"]), "Missing or duplicate days")
    quiet = sum(r["entries"] <= TEST["max_entries_per_day"] for r in rows)
    slots = sum(r["reactive_slots"] for r in rows)
    return dict(
        quiet_days=quiet,
        reactive_slots=slots,
        count_pass=int(quiet >= TEST["min_quiet_days"]),
        time_pass=int(100 * slots <= TEST["max_reactive_pct"] * SLOTS * len(rows)),
    )


def recovered(day):
    return (
        not day["active_at_start"]
        and day["detect_slots"] is not None
        and day["detect_slots"] <= CONFIG["detect_slots"]
        and day["recover_slots"] is not None
        and day["recover_slots"] <= CONFIG["recover_slots"]
    )
