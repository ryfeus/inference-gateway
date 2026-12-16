"""Opt-in simulation of the paired Phase 22 L4 bursts and staged model changes."""

from collections import defaultdict
from copy import copy
from dataclasses import dataclass
from math import ceil, isclose, isfinite
from pathlib import Path
from statistics import median

from fleet_calibration import CFG, Curves, need, rows
from fleet_sim import Simulation, Worker
from planning_workloads import INTERVAL, PLAN, burst
from validation_service import jobs

LIVE = Path("results/2026-12-14-l4-validation")
HOSTS = tuple(range(3))
STATES = ("cold", "retained")
LEVELS = (1, 2)


class StagedWorker(Worker):
    def tick(self, now):
        if not self.busy and not self.active and not self.prefill and self.queue:
            destination = self.queue[0].offer.model
            if destination != self.model:
                self.stats["switches"] += 1
                self.run(now, self.sim.switch_ms[destination], self.switch, destination)
                return
        super().tick(now)


class StagedSimulation(Simulation):
    """Use the same directional move time in placement and on the worker clock."""

    def __init__(self, fit, models, switch_ms, **settings):
        need(
            switch_ms.keys() == {"gen", "dec"}
            and all(isfinite(v) and v > 0 for v in switch_ms.values()),
            "Invalid model switch times",
        )
        # Disable the fixed surcharge in the historical placement heuristic.
        super().__init__(fit, models, switch_ms=0, **settings)
        self.switch_ms = switch_ms.copy()
        self.workers = [StagedWorker(i, m, self) for i, m in enumerate(models)]

    def cost(self, j, w):
        destination = j.offer.model
        delay = self.switch_ms[destination] if destination != w.model else 0
        return super().cost(j, w) + delay


@dataclass(frozen=True)
class Timing:
    pair_ms: float
    decode_scale: float

    def __post_init__(self):
        need(
            all(isfinite(x) and x > 0 for x in (self.pair_ms, self.decode_scale)),
            "Invalid burst timing",
        )

    def simulate(self, base, offers, state):
        """Predict a single burst. Retained means an immediate identical replay."""
        need(state in STATES and len(offers) in (8, 16), "Unsupported burst")
        for i in range(0, len(offers), 2):
            pair = offers[i : i + 2]
            need(
                {(r.kind, r.tokens, r.output) for r in pair}
                == {("routing", 4096, 10), ("interactive", 8192, 500)}
                and all(
                    r.model == "gen"
                    and r.at == i // 2 * 1000
                    and r.shared in (0, r.tokens * 3 // 4)
                    for r in pair
                ),
                "Unsupported pair",
            )

        # Preserve the original memory charges and event clock. Only replace service costs.
        fit = copy(base)
        if state == "cold":
            ratio = self.pair_ms / (base.prefill[4096, 0] + base.prefill[8192, 0])
            fit.prefill = {key: ms * ratio for key, ms in base.prefill.items()}
            chunk = CFG["step_tokens"]
        else:
            # Near-full prompt hits. Approximate a pair by two equal, single-step lookups.
            fit.prefill = dict.fromkeys(base.prefill, self.pair_ms / 2)
            chunk = 8192
        fit.steps = {
            width: [(tokens, ms * self.decode_scale) for tokens, ms in points]
            for width, points in base.steps.items()
        }
        return Simulation(fit, ["gen"], step_tokens=chunk).run(offers)


def measure(base, rep, level, state, records):
    """Fit effective costs from two clocks. No deadline outcomes enter the fit."""
    offers = burst(base, "interactive", level, rep, False)
    need(len(records) == len(offers), "Incomplete burst")
    first, finish = [], []
    for r, offer, payload in zip(records, offers, jobs(rep, level), strict=True):
        ttft, end = float(r["ttft_ms"]), float(r["finish_ms"])
        need(
            r["uid"] == offer.uid == payload["uid"]
            and r["sha"] == payload["sha"]
            and r["kind"] == offer.kind
            and int(r["output"]) == offer.output
            and int(r["prompt"]) == offer.tokens
            and 0 < ttft < end - offer.at
            and end <= PLAN["burst_seconds"][0] * 1000
            and isclose(end - offer.at, float(r["completion_ms"]), abs_tol=1e-5),
            "Invalid or mismatched service trace",
        )
        first.append(ttft)
        finish.append(end)

    pair_ms = max(first[:2])
    sim = Timing(pair_ms, 1).simulate(base, offers, state)
    stats = sim.workers[0].stats
    need(isclose(stats["busy_ms"], sim.last) and not sim.bytes, "Unexpected idle or transfer")
    # At continuous occupancy the residual after prefill is decode-only wall time.
    prefill = stats["prefill_ms"]
    need(prefill < min(sim.last, max(finish)), "No decode time")
    return Timing(pair_ms, (max(finish) - prefill) / (sim.last - prefill))


@dataclass(frozen=True)
class Profile:
    cold: Timing
    retained: Timing
    switch_ms: dict[str, float]
    move_slots: int

    def simulate(self, base, offers, state):
        need(state in STATES, "Unknown cache state")
        timing = self.cold if state == "cold" else self.retained
        return timing.simulate(base, offers, state)

    def training_rates(self, base, state, rates):
        """Change only the two measured shapes, using Phase 18 training orders."""
        result = rates.copy()
        for level in LEVELS:
            wins = offered = 0
            for rep in HOSTS:
                offers = burst(base, "interactive", level, rep, True)
                sim = self.simulate(base, offers, state)
                wins += sum(j.won for j in sim.jobs.values())
                offered += len(offers)
            result[0, level, 1, 0] = wins / offered
        return result


def calibrate(base, generation, moves, holdout=None):
    need(holdout is None or holdout in HOSTS, "Unknown host")
    hosts = [rep for rep in HOSTS if rep != holdout]
    groups = defaultdict(list)
    for r in generation:
        groups[int(r["rep"]), int(r["level"]), r["state"]].append(r)
    need(
        set(groups) == {(i, n, s) for i in HOSTS for n in LEVELS for s in STATES},
        "Unexpected service matrix",
    )

    def timing(state):
        samples = [measure(base, i, n, state, groups[i, n, state]) for i in hosts for n in LEVELS]
        return Timing(median(t.pair_ms for t in samples), median(t.decode_scale for t in samples))

    need(sorted(int(r["rep"]) for r in moves) == list(HOSTS), "Invalid move matrix")
    delays = {}
    for model, field in (("gen", "to_generation_s"), ("dec", "to_decider_s")):
        delays[model] = [float(r[field]) for r in moves if int(r["rep"]) in hosts]
    seconds = delays["gen"] + delays["dec"]
    need(all(isfinite(t) and t > 0 for t in seconds), "Invalid move time")
    return Profile(
        timing("cold"),
        timing("retained"),
        {model: median(times) * 1000 for model, times in delays.items()},
        ceil(max(seconds) / INTERVAL),
    )


def load_profile(holdout=None):
    return calibrate(Curves(), rows(LIVE / "generation.csv"), rows(LIVE / "moves.csv"), holdout)
