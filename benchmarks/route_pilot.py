"""Local counterfactuals from earlier L4 measurements. No serving or AWS calls."""

import argparse
import csv
import hashlib
import heapq
import json
from pathlib import Path
from statistics import median

from fleet_report import write
from route_cases import (
    HOT,
    ORDERS,
    PRESSURE,
    SHOCKS,
    Residency,
    placement,
    predict,
    require,
    seeds,
    trace,
)

SCHEDULE = Path("results/2026-12-09-l4-scheduling/calibration.csv")
HITS = Path("results/2026-12-11-l4-sglang/pressure-pairs.csv")


def probes():
    with SCHEDULE.open() as f:
        rows = list(csv.DictReader(f))
    times = {
        (r["kind"], int(r["repeat"]), r["variant"]): 1000 * float(r["ttft"])
        for r in rows
        if r["variant"] in ("cold", "warm")
    }
    for kind in sorted({r["kind"] for r in rows}):
        for rep in (0, 1):

            def saving(r, kind=kind):
                return times[kind, r, "cold"] - times[kind, r, "warm"]

            for queue in (0, 250, 500, 1000, 2000, 3000, 4000):
                choices = {"idle": False, "home": True, "remaining": queue <= saving(1 - rep)}
                for policy, warm in choices.items():
                    warm_ms = times[kind, rep, "warm"] + queue
                    cold_ms = times[kind, rep, "cold"]
                    yield dict(
                        kind=kind,
                        repeat=rep,
                        queue_ms=queue,
                        policy=policy,
                        predicted_saving_ms=saving(1 - rep),
                        actual_saving_ms=saving(rep),
                        chose_warm=int(warm),
                        regret_ms=(warm_ms if warm else cold_ms) - min(warm_ms, cold_ms),
                    )


def fit():
    with HITS.open() as f:
        pairs = [r for r in csv.DictReader(f) if r["mode"] == "bf16"]
    return {
        warm: median(float(r["ttft_ms"]) for r in pairs if int(r["device"]) == 1024 * warm)
        for warm in (False, True)
    }


def simulate(rep, order, slots, policy, shock, times):
    """Deterministic one-at-a-time workers. Process completions before equal-time releases."""
    caches = [Residency(1024 * slots, keys) for keys in seeds(rep, order)]
    costs = [{(1024, warm): ms for warm, ms in times.items()}] * 2
    events, pending, rows = [], [[], []], {}
    items = trace(rep, order)

    def start(h, now):
        seq, estimate, _ = pending[h][0]
        item = items[seq]
        pending[h][0] = (seq, estimate, now)
        pause = item.phase == "trigger" and shock == "delay"
        hit = item.key in caches[h].entries and not pause
        done = now + times[hit]
        rows[seq].update(
            start=now,
            finish=done,
            hit=int(hit),
            computed=0 if pause else 32 if hit else 1056,
            won=int(not pause and done <= item.at + item.deadline),
        )
        heapq.heappush(events, (done, h))

    def advance(until):
        while events and events[0][0] <= until:
            now, h = heapq.heappop(events)
            item = items[pending[h].pop(0)[0]]
            if item.phase != "trigger" or shock != "delay":
                caches[h].touch(item.key, item.prefix)
            if pending[h]:
                start(h, now)

    for item in items:
        advance(item.at)
        estimates = predict(item, item.at, pending, caches, costs)
        h = placement(item, policy, shock, estimates, item.at)
        rows[item.seq] = dict(phase=item.phase, at=item.at, lane=h)
        if h is None:
            rows[item.seq].update(start=None, finish=item.at, hit=None, computed=0, won=0)
            continue
        pending[h].append((item.seq, estimates[h]["service"], None))
        if len(pending[h]) == 1:
            start(h, item.at)
    advance(float("inf"))
    require(not any(pending) and len(rows) == len(items), "Incomplete simulation")
    return list(rows.values())


def sweep_stats(rows):
    for phase in dict.fromkeys(r["phase"] for r in rows if r["phase"] != "trigger"):
        group = [r for r in rows if r["phase"] == phase]
        require(len(group) == 2 * HOT, "Partial sweep")
        yield dict(
            phase=phase,
            offered=len(group),
            rejected=sum(r["lane"] is None for r in group),
            misses=sum(r["hit"] == 0 for r in group),
            computed=sum(r["computed"] for r in group),
            wins=sum(r["won"] for r in group),
            max_queue_ms=max(
                (r["start"] - r["at"] for r in group if r["start"] is not None), default=0
            ),
        )


def main(dest):
    dest.mkdir(parents=True, exist_ok=True)
    times = fit()
    comparisons = list(probes())
    write(dest / "pilot-routing.csv", comparisons)
    sweeps = []
    for rep in range(3):
        for order in ORDERS:
            for slots in (HOT, HOT + 1):
                for policy in PRESSURE:
                    for shock in SHOCKS:
                        rows = simulate(rep, order, slots, policy, shock, times)
                        sweeps.extend(
                            dict(
                                repeat=rep,
                                order=order,
                                slots=slots,
                                policy=policy,
                                shock=shock,
                                **r,
                            )
                            for r in sweep_stats(rows)
                        )
    write(dest / "pilot-sweeps.csv", sweeps)
    meta = dict(
        source="Simulation using earlier single-L4 timings",
        warm_ms=times[True],
        cold_ms=times[False],
        sha256={
            str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (
                SCHEDULE,
                HITS,
                Path("benchmarks/route_pilot.py"),
                Path("benchmarks/route_cases.py"),
            )
        },
    )
    (dest / "pilot.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    main(parser.parse_args().dest)
