"""Replay Phase 18B from the frozen service table, without provisioning workers."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

from fleet_calibration import need, sha
from fleet_planner import WEIGHTS, Fleet, rates_for, static_plan
from fleet_report import write
from hybrid_planner import CONFIG, CONTROLS, SPEC, rollout, traces, transitions
from planning_report import SECONDS, TOTALS
from planning_workloads import INTERVAL, PLAN, POOLS, SLOTS, load_bursts

BASE = Path("results/2026-12-12-simulated-planning")
CONTRACT = Path("plans/phase18b-hybrid.md")
POLICIES = (*CONTROLS, *CONFIG["rules"])
REPEATS = len(PLAN["seeds"])


def setup():
    meta = json.loads((BASE / "provenance.json").read_bytes())
    for root, items in ((Path("."), meta["inputs"]), (BASE, meta["tables"])):
        for path, digest in items.items():
            need(sha(root / path) == digest, f"Phase 18 input changed: {path}")
    seeds = CONFIG["seeds"]
    need(len(seeds) == len(set(seeds)) and not set(seeds) & set(PLAN["seeds"]), "Invalid seeds")
    rows = load_bursts(BASE)
    train = rates_for([r for r in rows if r["variant"] == "train"])
    tables = defaultdict(dict)
    for r in rows:
        key = (POOLS.index(r["pool"]), r["level"], r["workers"], r["split"])
        tables[r["variant"], r["repeat"]][key] = r
    return train, tables


def fleet_for(opts):
    return Fleet(
        opts.get("workers", PLAN["workers"]), opts.get("switch_intervals", PLAN["switch_intervals"])
    )


def verify_controls(train, tables):
    """Compare actual model moves, layouts and scores against every original control."""
    with (BASE / "timeline.csv").open() as f:
        original = [r for r in csv.DictReader(f) if r["policy"] in CONTROLS]
    checked = 0
    for name, opts in PLAN["scenarios"].items():
        fleet = fleet_for(opts)
        for rep, seed in enumerate(PLAN["seeds"]):
            history, actual = traces(seed, opts)
            table = tables[name if (name, rep) in tables else "recurring", rep]
            for policy in CONTROLS:
                for t, step in enumerate(rollout(fleet, history, actual, train, policy)):
                    row = original[checked]
                    cells = [table[i, actual[t][i], n, k] for i, (n, k) in enumerate(step.layout)]
                    value = sum(
                        w * r["wins"] / r["offered"] for w, r in zip(WEIGHTS, cells, strict=True)
                    )
                    need(
                        (row["scenario"], int(row["seed"]), row["policy"], int(row["slot"]))
                        == (name, seed, policy, t)
                        and step.move == int(row["move_to_gen"])
                        and step.ready == (int(row["gen_ready"]), int(row["dec_ready"]))
                        and [int(row[p]) for p in POOLS] == [r["cell"] for r in cells]
                        and abs(float(row["score_pct"]) - 100 * value / sum(WEIGHTS)) < 1e-6,
                        "Original schedule mismatch",
                    )
                    checked += 1
    need(checked == len(original), "Missing baseline")
    return checked


def audit(fleet, initial, steps):
    """Independent capacity ledger. Count arrivals before dispatch at each boundary."""
    g, d = fleet.ready(initial)
    arrivals = Counter()
    for t, step in enumerate(steps):
        g += max(arrivals[t], 0)
        d -= min(arrivals[t], 0)
        move = step.move
        need(move in (-1, 0, 1), "Invalid move")
        if fleet.delay:
            g += min(move, 0)
            d -= max(move, 0)
            arrivals[t + fleet.delay] += move
        else:
            g += move
            d -= move
        need(
            step.ready == (g, d)
            and min(g, d) >= 2
            and len(step.layout) == 4
            and all(0 <= k < n for n, k in step.layout)
            and sum(n for n, k in step.layout[:2]) <= g
            and sum(n for n, k in step.layout[2:]) <= d,
            "Invalid worker budget",
        )
    lost = sum(fleet.size - sum(s.ready) for s in steps)
    moves = sum(abs(s.move) for s in steps)
    need(
        len(steps) == SLOTS
        and lost == moves * fleet.delay
        and not any(t >= SLOTS and v for t, v in arrivals.items()),
        "Unfinished move",
    )
    return dict(moves=moves, unavailable_h=lost * INTERVAL / 3600)


def score(steps, actual, table, totals):
    scores = []
    cells = []
    for step, levels in zip(steps, actual, strict=True):
        value = 0
        ids = []
        for i, (n, k) in enumerate(step.layout):
            r = table[i, levels[i], n, k]
            ids.append(r["cell"])
            need(
                r["offered"]
                == sum(
                    r[key]
                    for key in (
                        "completed",
                        "rejected",
                        "withdrawn",
                        "expired",
                        "timeout",
                        "capacity",
                    )
                )
                and 0 <= r["wins"] <= r["completed"],
                "Invalid offer accounting",
            )
            for key in TOTALS:
                totals[i][key] += r[key] * r["bursts"]
            value += WEIGHTS[i] * r["wins"] / r["offered"]
        scores.append(100 * value / sum(WEIGHTS))
        cells.append(ids)
    return mean(scores), cells


def run_case(name, opts, train, tables, output):
    fleet = fleet_for(opts)
    days = []
    totals = {policy: [Counter() for _ in POOLS] for policy in POLICIES}
    for seed in CONFIG["seeds"]:
        history, actual = traces(seed, opts)
        initial, _ = static_plan(history, train, fleet)
        digest = hashlib.sha256(json.dumps(actual).encode()).hexdigest()
        for policy in POLICIES:
            steps = list(rollout(fleet, history, actual, train, policy))
            moves = audit(fleet, initial, steps)
            counts = transitions(steps, opts)
            scores = {}
            orders = []
            for rep in range(REPEATS):
                table = tables[opts.get("service", "recurring"), rep]
                value, ids = score(steps, actual, table, totals[policy])
                scores[f"score_{rep}"] = value
                orders.append(ids)
            day = dict(
                scenario=name,
                seed=seed,
                policy=policy,
                score_pct=mean(scores.values()),
                **scores,
                **moves,
                **counts,
                demand_sha256=digest,
            )
            days.append(day)
            events = [[s.move, *s.ready, s.reactive, s.error] for s in steps]
            output.write(
                (
                    json.dumps(
                        dict(day=day, actual=actual, steps=events, cells=orders),
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                    + "\n"
                ).encode()
            )
    tiers = []
    for policy, groups in totals.items():
        for i, c in enumerate(groups):
            ref = totals["static"][i]
            need(c["offered"] == ref["offered"] and c["cold"] == ref["cold"], "Different demand")
            tiers.append(
                dict(
                    scenario=name,
                    policy=policy,
                    pool=POOLS[i],
                    **c,
                    attainment_pct=100 * c["wins"] / c["offered"],
                    useful_s=c["wins"] / (len(CONFIG["seeds"]) * REPEATS * SECONDS),
                )
            )
    return days, tiers


def compare(days, tiers, name):
    records = {(r["policy"], r["seed"]): r for r in days}
    rates = {(r["policy"], r["pool"]): r["attainment_pct"] for r in tiers}
    reference = "forecast_joint" if name == "recurring" else "reactive"
    results = []
    for policy in POLICIES:
        group = [records[policy, seed] for seed in CONFIG["seeds"]]
        deltas = {
            p: [r["score_pct"] - records[p, r["seed"]]["score_pct"] for r in group]
            for p in CONTROLS
        }
        retained = sum(
            gap >= -CONFIG["retention_pp"]
            and (name == "recurring" or gain >= CONFIG["disruption_gain_pp"])
            for gap, gain in zip(deltas[reference], deltas["forecast_joint"], strict=True)
        )
        protected = min(rates[policy, p] - rates[reference, p] for p in POOLS[::2])
        primary = name in ("recurring", "shift_6h", "unpredictable")
        recoveries = sum(
            r["detect_slots"] is not None
            and r["detect_slots"] <= CONFIG["detect_slots"]
            and r["recover_slots"] is not None
            and r["recover_slots"] <= CONFIG["recover_slots"]
            for r in group
        )
        results.append(
            dict(
                scenario=name,
                policy=policy,
                median_score_pct=median(r["score_pct"] for r in group),
                **{f"vs_{p}_pp": median(d) for p, d in deltas.items()},
                min_vs_reactive_pp=min(deltas["reactive"]),
                max_vs_reactive_pp=max(deltas["reactive"]),
                moves=median(r["moves"] for r in group),
                unavailable_h=median(r["unavailable_h"] for r in group),
                reactive_pct=100 * mean(r["reactive_slots"] for r in group) / SLOTS,
                entries=sum(r["entries"] for r in group),
                days_with_entry=sum(r["entries"] > 0 for r in group),
                retained_days=retained if primary else None,
                protected_margin_pp=protected if primary else None,
                score_pass=int(
                    retained >= CONFIG["min_days"] and protected >= -CONFIG["protected_loss_pp"]
                )
                if primary and policy in CONFIG["rules"]
                else None,
                recovered_days=recoveries
                if name == "temporary" and policy in CONFIG["rules"]
                else None,
            )
        )
    return results


def profiles(archive, tables, tiers):
    """Localize interactive losses and mode changes in the perturbation tests."""
    cells = {r["cell"]: r for table in tables.values() for r in table.values()}
    bins = defaultdict(Counter)
    with gzip.open(archive, "rt") as f:
        for line in f:
            record = json.loads(line)
            day = record["day"]
            name, policy = day["scenario"], day["policy"]
            if name not in ("shift_6h", "temporary", "spike", "short") or policy not in (
                "reactive",
                "hybrid",
                "fast",
            ):
                continue
            for t, step in enumerate(record["steps"]):
                counts = bins[name, policy, t]
                counts["reactive_days"] += int(step[3])
                for order in record["cells"]:
                    cell = cells[order[t][0]]
                    need(cell["pool"] == "interactive", "Wrong tier")
                    for key in ("offered", "wins"):
                        counts[key] += cell[key] * cell["bursts"]
    for row in tiers:
        name, policy = row["scenario"], row["policy"]
        if row["pool"] == "interactive" and (name, policy, 0) in bins:
            for key in ("offered", "wins"):
                need(
                    sum(bins[name, policy, t][key] for t in range(SLOTS)) == row[key],
                    "Interval totals disagree with pooled results",
                )
    return [
        dict(scenario=name, policy=policy, slot=t, **c) for (name, policy, t), c in bins.items()
    ]


def run(dest, archive):
    train, tables = setup()
    verified = verify_controls(train, tables)
    print("Original intervals matched", verified, flush=True)
    dest.mkdir(exist_ok=True, parents=True)
    archive.parent.mkdir(exist_ok=True, parents=True)
    reports = {"days": [], "tiers": [], "summary": []}
    with (
        archive.open("wb") as f,
        gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0, compresslevel=4) as output,
    ):
        for name, opts in CONFIG["scenarios"].items():
            days, tiers = run_case(name, opts, train, tables, output)
            reports["days"].extend(days)
            reports["tiers"].extend(tiers)
            reports["summary"].extend(compare(days, tiers, name))
            print(name, len(days), "plans", flush=True)
    reports["profiles"] = profiles(archive, tables, reports["tiers"])
    for name, rows in reports.items():
        write(dest / f"{name}.csv", rows)
    sources = [
        CONTRACT,
        SPEC,
        BASE / "provenance.json",
        Path("benchmarks/hybrid_planner.py"),
        Path("benchmarks/hybrid_report.py"),
    ]
    meta = dict(
        phase="18B",
        simulation=True,
        paid_workers=0,
        inputs={str(p): sha(p) for p in sources},
        phase18_matched_intervals=verified,
        policy_days=len(reports["days"]),
        service_orderings_per_day=REPEATS,
        archive_sha256=sha(archive),
        tables={k + ".csv": sha(dest / f"{k}.csv") for k in reports},
    )
    (dest / "provenance.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    run(args.dest, args.archive)
