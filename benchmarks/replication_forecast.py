"""Freeze Phase 12 two-worker predictions and the original Phase 15 causal pilot."""

import argparse
import json
from pathlib import Path

from fleet_calibration import SOURCES, Curves, interpolate, sha
from fleet_sim import Job, Offer, Simulation
from replication_cases import POLICIES, SEEDS, SLOTS, Router, inputs, prepare
from report import percentile
from residency_cases import digest
from route_cases import HOT, ORDERS, PRESSURE, SHOCKS, require
from route_pilot import fit, simulate


def costs_for(curves, requests):
    # Interpolate the original cold totals by uncached length. Preserve
    # measured points and the fixed TTFT overhead for a 32-token suffix.
    anchors = [(0, 45), *sorted((n, v) for (n, h), v in curves.prefill.items() if not h)]
    costs = {}
    for r in requests:
        times = []
        for cached in (0, r.prefix):
            ms = curves.prefill.setdefault(
                (r.tokens, cached), interpolate(anchors, r.tokens - cached)
            )
            times.append(round(ms + curves.step(1, r.tokens) * (r.outputs - 1), 6))
        costs[f"{r.tokens}/{r.prefix}/{r.outputs}"] = times
    return costs


class Pair(Simulation):
    def __init__(self, curves, policy, capacity, costs, offers):
        super().__init__(
            curves, ["gen", "gen"], host_multiple=0, causal_slots=capacity + 64, policy="predicted"
        )
        self.router = Router(policy, capacity, costs)
        self.items = {str(r.seq): r for r in offers}

    @staticmethod
    def offer(r):
        first, due = r.limits
        return Offer(
            str(r.seq), r.at, "gen", r.kind, r.key, r.tokens, due, first, r.prefix, r.outputs
        )

    def arrive(self, now, j):
        for r, h, _ in self.router.place(self.items[j.offer.uid], now):
            job = j
            if r.seq < 0:
                job = Job(self.offer(r))
                self.items[job.offer.uid] = r
                self.jobs[job.offer.uid] = job
            self.workers[h].submit(job, now)

    def end(self, j, now, status="ok"):
        super().end(j, now, status)
        self.router.finish(self.items[j.offer.uid], j.worker, status == "ok")

    def predict(self, offers):
        self.run([self.offer(r) for r in offers])
        require(not any(self.router.pending), "Unfinished predictions")
        jobs = [self.jobs[str(r.seq)] for r in offers]
        wins = sum(j.won for j in jobs)
        return dict(
            offers=len(jobs),
            wins=wins,
            rate=round(1000 * wins / self.last, 7),
            seconds=round(self.last / 1000, 7),
            copies=len(self.jobs) - len(jobs),
            ttft95_ms=round(percentile([j.first - j.offer.at for j in jobs], 0.95), 7),
        )


def freeze(window, encode):
    require(
        digest(window) == "76cb97be6ba3245ed35231fc98ec85eec567144a2be6208634087ccb1a0f1495",
        "Unexpected Phase 17A window",
    )
    frozen = dict(
        inputs={},
        costs={},
        predictions={},
        controls={},
        calibration={str(f): sha(f) for f in SOURCES},
    )
    curves = Curves()
    for arm, slots in SLOTS.items():
        for rep in range(len(SEEDS)):
            offers, prompts = prepare(arm, rep, encode, window)
            tag = f"{arm}-{rep}"
            frozen["inputs"][tag] = inputs(offers, prompts)
            costs = costs_for(curves, offers + [r.copy() for r in offers if r.shared])
            frozen["costs"].update(costs)
            frozen["predictions"][tag] = {
                policy: Pair(curves, policy, slots * 1024, costs, offers).predict(offers)
                for policy in POLICIES
            }
    times = fit()
    for arm in ("tight", "spare"):
        for rep in range(3):
            for order in ORDERS:
                for policy in PRESSURE:
                    for shock in SHOCKS:
                        jobs = simulate(rep, order, HOT + int(arm == "spare"), policy, shock, times)
                        name = f"{arm}-{rep}/{order}-{policy}-{shock}"
                        wins = sum(j["won"] for j in jobs)
                        frozen["controls"][name] = dict(
                            wins=wins,
                            offers=len(jobs) - 1,
                            rate=round(1000 * wins / max(j["finish"] for j in jobs), 7),
                        )
    return frozen


if __name__ == "__main__":
    from tokenizers import Tokenizer

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("tokenizer", type=Path)
    cli.add_argument("window", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    require(
        sha(args.tokenizer) == "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
        "Qwen tokenizer mismatch",
    )
    tok = Tokenizer.from_file(str(args.tokenizer))
    result = freeze(
        json.loads(args.window.read_text()), lambda s: tok.encode(s, add_special_tokens=False).ids
    )
    args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(sha(args.output))
