"""Phase 18. Calibrate layouts and evaluate fresh bursts using the Phase 12 simulator."""

import argparse
import csv
import gzip
import hashlib
import json
import random
from collections import Counter
from dataclasses import replace
from pathlib import Path

from fleet_calibration import CFG, Curves, need
from fleet_report import checks, write
from fleet_sim import Simulation
from fleet_workloads import decisions, generation, validate
from report import percentile

SPEC = Path("experiments/fleet-planning.json")
PLAN = json.loads(SPEC.read_bytes())
POOLS = tuple(PLAN["pools"])
INTERVAL = PLAN["interval_minutes"] * 60
SLOTS = PLAN["intervals"]


def demand(seed, day, shift=0, random_blocks=False):
    """Indices represent burst sizes, not observations of realized completions."""
    noise = random.Random(f"noise-{seed}-{day}")
    blocks = random.Random(f"blocks-{seed}-{day}")
    profiles = PLAN["profiles"]
    result = []
    for i in range(SLOTS):
        if random_blocks:
            if i % 4 == 0:
                profile = blocks.choice(profiles)
        else:
            profile = profiles[((i + shift) % SLOTS) * len(profiles) // SLOTS]
        row = []
        for level in profile:
            if noise.random() < PLAN["noise_probability"]:
                level += noise.choice((-1, 1))
            row.append(max(1, min(level, len(PLAN["levels"]))))
        result.append(tuple(row))
    return result


def burst(fit, pool, level, repeat, train, jitter_ms=0):
    """Match shapes and labels across layouts. Only the ordering seed changes by fold."""
    seed = f"{train}-{repeat}-{pool}"
    rng = random.Random("order-" + seed)
    jitter = random.Random("jitter-" + seed)
    items = []
    i = POOLS.index(pool)
    if i < 2:
        kinds = ("routing", "interactive") if i == 0 else ("background", "offline")
        candidates = {k: [r for r in generation(repeat) if r.kind == k] for k in kinds}
        for group in candidates.values():
            rng.shuffle(group)
        for n in range(level * PLAN["generation_pairs_per_level"][i]):
            for k in rng.sample(kinds, 2):
                group = candidates[k]
                r = group[n % len(group)]
                # Simultaneous pairs, one arrival pair per second.
                items.append(replace(r, uid=f"{k}-{n}", at=n * 1000))
    else:
        for group in range(level * PLAN["decision_groups_per_level"]):
            work = ("handoff", "verification")[(group + repeat) % 2]
            cold = 0
            for r in decisions(fit, work):
                if r.kind == "cold":
                    cold += 1
                    if (cold + group) % 2 != i - 2:
                        continue
                elif r.kind != pool:
                    continue
                items.append(
                    replace(
                        r,
                        uid=f"{group}/{r.uid}",
                        key=f"{group}/{r.key}",
                        at=r.at + group * CFG["group_gap_ms"],
                    )
                )
        # Randomize simultaneous admissions without changing deadlines.
        rng.shuffle(items)
    if jitter_ms:
        items = [replace(r, at=r.at + jitter.uniform(0, jitter_ms)) for r in items]
    return sorted(items, key=lambda r: r.at)


def layouts(max_workers):
    """0 denotes a full replica pool. Otherwise split is the first-stage count."""
    for workers in range(1, max_workers + 1):
        for split in range(workers):
            yield workers, split


def evaluate(fit, offers, workers, split, seconds, scale, link):
    sim = Simulation(fit, [offers[0].model] * workers, split=split, scale=scale, link_gbps=link)
    sim.run(offers)
    need(sim.last <= seconds * 1000, f"Burst exceeds window: {sim.last} ms > {seconds}s")
    jobs = list(sim.jobs.values())
    scored = [j for j in jobs if j.offer.kind != "cold"]
    cold = [j for j in jobs if j.offer.kind == "cold"]
    states = Counter(j.status for j in scored)
    won = [j for j in scored if j.won]
    need(
        len(jobs) == len(offers) and len(scored) > 0 and all(j.finish >= j.offer.at for j in jobs),
        "Invalid drain",
    )
    need(
        not states.keys() - {"ok", "withdrawn", "expired", "timeout", "rejected", "capacity"},
        "Unknown outcome",
    )
    need(
        all(0 <= w.stats["busy_ms"] <= sim.last + 1e-6 for w in sim.workers), "Impossible busy time"
    )
    return dict(
        offered=len(scored),
        wins=len(won),
        completed=states["ok"],
        useful_tokens=sum(j.offer.output for j in won),
        rejected=states["rejected"],
        expired=states["expired"],
        withdrawn=states["withdrawn"],
        timeout=states["timeout"],
        capacity=states["capacity"],
        cold=len(cold),
        cold_ok=sum(j.status == "ok" for j in cold),
        transferred=sim.bytes,
        busy_ms=sum(w.stats["busy_ms"] for w in sim.workers),
        drain_ms=sim.last,
        p95_ms=percentile([j.finish - j.offer.at for j in scored if j.status == "ok"], 0.95),
    ), jobs


def variants():
    # Avoid replaying an identical service cell for every demand forecast and move cost.
    yield "train", {}
    for name, opts in PLAN["scenarios"].items():
        if name == "recurring" or opts.keys() & {"scale", "link_gbps", "jitter_ms"}:
            yield name, opts


def replay(dest, archive):
    fit = Curves()
    dest.mkdir(parents=True, exist_ok=True)
    archive.parent.mkdir(parents=True, exist_ok=True)
    write(dest / "validation.csv", checks(validate(fit)))
    need(
        (dest / "validation.csv").read_bytes()
        == Path("results/2026-12-11-simulated-fleet/validation.csv").read_bytes(),
        "Phase 12 drift",
    )
    rows = []
    count = 0
    with (
        archive.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=3) as output,
    ):
        for variant, opts in variants():
            for rep in range(len(PLAN["seeds"])):
                for pool, seconds in zip(POOLS, PLAN["burst_seconds"], strict=True):
                    need(INTERVAL % seconds == 0, "Fractional wave")
                    for level in PLAN["levels"]:
                        offers = burst(
                            fit, pool, level, rep, variant == "train", opts.get("jitter_ms", 0)
                        )
                        fingerprint = hashlib.sha256(repr(offers).encode()).hexdigest()
                        for n, k in layouts(PLAN["workers"] - 3):
                            metrics, jobs = evaluate(
                                fit,
                                offers,
                                n,
                                k,
                                seconds,
                                opts.get("scale", 1),
                                opts.get("link_gbps", CFG["link_gbps"]),
                            )
                            cell = len(rows)
                            rows.append(
                                dict(
                                    cell=cell,
                                    variant=variant,
                                    repeat=rep,
                                    pool=pool,
                                    level=level,
                                    workers=n,
                                    split=k,
                                    bursts=INTERVAL // seconds,
                                    input_sha=fingerprint,
                                    **metrics,
                                )
                            )
                            # One private record per wave. UIDs, deadlines and references
                            # can be reproduced from the paired, hashed input fixture.
                            record = [
                                cell,
                                [
                                    [
                                        j.offer.uid,
                                        j.status,
                                        j.start,
                                        j.first,
                                        j.finish,
                                        j.hit,
                                        j.worker,
                                        j.transfer,
                                        j.won,
                                    ]
                                    for j in jobs
                                ],
                            ]
                            output.write(
                                (
                                    json.dumps(record, separators=(",", ":"), allow_nan=False)
                                    + "\n"
                                ).encode()
                            )
                            count += len(jobs)
            print(variant, len(rows), "cells,", count, "offer outcomes", flush=True)
    write(dest / "bursts.csv", rows)


def load_bursts(dest):
    with (dest / "bursts.csv").open() as f:
        return [
            {
                k: v
                if k in ("variant", "pool", "input_sha")
                else (float(v) if v else None)
                if k.endswith("_ms")
                else int(v)
                for k, v in row.items()
            }
            for row in csv.DictReader(f)
        ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    replay(args.dest, args.archive)
