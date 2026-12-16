"""Freeze prediction rules independently of new timing outcomes. Only FIFO, one worker."""

from dataclasses import replace
from statistics import median

from dispatch_cases import offers
from fleet_calibration import Curves, interpolate, need
from fleet_sim import Simulation
from fleet_workloads import DEC_END, decisions
from tail_cases import key, schedule

STEPS = (
    "phase12",
    "priority_match",
    "length_match",
    "dispatch_cutoff",
    "calibrated",
    "observed_order",
)


class Probes(Curves):
    def __init__(self, calibration):
        super().__init__()
        # Matched synthetic probes only. The agent ramp never contributes a service time.
        for size in (1024, 2048, 4096):
            group = [r for r in calibration if r["experiment"] == "probe" and r["size"] == size]
            need(sorted(r["repeat"] for r in group) == [0, 1, 2], "Missing or duplicate encode")
            (tokens,) = {r["tokens"] for r in group}
            self.encodes = [(n, v) for n, v in self.encodes if n != tokens]
            self.encodes.append((tokens, median(r["service_ms"] for r in group)))
            if size == 4096:
                continue
            for width in (1, 2, 3, 4):
                q = [
                    r
                    for r in calibration
                    if r["experiment"] == "question" and r["size"] == size and r["width"] == width
                ]
                need(sorted(r["repeat"] for r in q) == [0, 1, 2], "Missing or duplicate question")
                self.queries.setdefault(tokens, {})[width] = median(r["service_ms"] for r in q)
        self.encodes.sort()
        need(all(v > 0 for _, v in self.encodes), "Invalid calibration")

    def query(self, tokens, batch):
        return interpolate(
            [
                (n, interpolate(sorted(costs.items()), batch))
                for n, costs in sorted(self.queries.items())
            ],
            tokens,
        )


def predict(base, fit, workload, condition, lengths, margin, step, arrivals=None):
    idx = STEPS.index(step)
    curves = fit if idx >= 4 else base
    seeds = {}
    old = {key(e): r for e, r in zip(offers(workload), decisions(base, workload), strict=True)}
    jobs = []
    for event in schedule(workload, condition):
        name = key(event)
        r = replace(old[name], uid=name, at=event["at"])
        if idx >= 2:
            r = replace(r, tokens=lengths[event["name"]])
        if r.kind != "cold":
            seeds[r.obj] = None
        if idx == 5:
            # Retrospective diagnostic only. Keep all offers, even those denied admission.
            release = arrivals[name]
            delay = release - r.at
            r = replace(
                r, at=release, due=max(0, r.due - delay), withdraw=max(0, r.withdraw - delay)
            )
        jobs.append(r)
    sim = Simulation(
        curves,
        ["dec"],
        host_multiple=0,
        frozen_mib=512,
        match_priority=idx >= 1,
        dispatch_margin_ms=margin if idx >= 3 else 0,
        decision_batch=16 if idx >= 1 else 4,
    )
    return sim.run(jobs, DEC_END, seeds)
