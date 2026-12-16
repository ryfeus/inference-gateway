"""Replace only observed fleet cells and model move delay in Phase 18 scorecards."""

import csv
import math
from pathlib import Path
from statistics import median

from fleet_planner import POLICIES, Fleet, rates_for
from fleet_report import write
from overhead_cases import require
from planning_report import score
from planning_workloads import INTERVAL, PLAN, POOLS, demand, load_bursts

BASE = Path("results/2026-12-12-simulated-planning")
SCENARIOS = ("recurring", "shift_6h")
VARIANTS = ("original", "delay", "cold", "retained")


def move_slots(transitions):
    times = [r[k] for r in transitions for k in ("to_generation_s", "to_decider_s")]
    require(len(times) == 6 and all(math.isfinite(t) and t > 0 for t in times), "Invalid move")
    return math.ceil(max(times) / INTERVAL)


def replacements(bursts):
    indexed = {}
    for r in bursts:
        key = r["rep"], r["level"], r["state"]
        require(
            key not in indexed
            and r["offered"] == r["level"] * 8
            and 0 <= r["wins"] <= r["offered"],
            "Invalid service result",
        )
        indexed[key] = r
    require(
        set(indexed)
        == {(r, level, s) for r in range(3) for level in (1, 2) for s in ("cold", "retained")},
        "Missing service cell",
    )
    return indexed


def replay(transitions, bursts, dest):
    rows = load_bursts(BASE)
    train = rates_for([r for r in rows if r["variant"] == "train"])
    indexed = replacements(bursts)
    delay = move_slots(transitions)
    with (BASE / "runs.csv").open() as f:
        reference = {
            (r["seed"], r["scenario"], r["policy"]): float(r["score_pct"])
            for r in csv.DictReader(f)
        }
    runs, summaries = [], []
    for scenario in SCENARIOS:
        for variant in VARIANTS:
            fleet = Fleet(
                PLAN["workers"], PLAN["switch_intervals"] if variant == "original" else delay
            )
            for rep, seed in enumerate(PLAN["seeds"]):
                table = {
                    (POOLS.index(r["pool"]), r["level"], r["workers"], r["split"]): r
                    for r in rows
                    if r["variant"] == "recurring" and r["repeat"] == rep
                }
                if variant in ("cold", "retained"):
                    for level in (1, 2):
                        key = 0, level, 1, 0
                        r = indexed[rep, level, variant]
                        table[key] = dict(
                            table[key],
                            wins=r["wins"],
                            useful_tokens=r["useful_tokens"],
                            completed=r["offered"],
                            rejected=0,
                            expired=0,
                            withdrawn=0,
                            timeout=0,
                            capacity=0,
                        )
                history = [x for day in range(PLAN["history_days"]) for x in demand(seed, day)]
                actual = demand(seed, PLAN["history_days"], **PLAN["scenarios"][scenario])
                for policy in POLICIES:
                    result, tiers, _ = score(fleet, history, actual, train, table, policy)
                    if variant == "original":
                        require(
                            abs(result["score_pct"] - reference[str(seed), scenario, policy])
                            < 1e-6,
                            "Original score drift",
                        )
                    record = dict(
                        scenario=scenario,
                        variant=variant,
                        move_slots=fleet.delay,
                        seed=seed,
                        policy=policy,
                        score_pct=result["score_pct"],
                        moves=result["switches"],
                    )
                    for t in tiers:
                        for metric in ("wins", "offered"):
                            record[f"{t['pool']}_{metric}"] = t[metric]
                    runs.append(record)
            summaries.extend(summarize(runs[-len(POLICIES) * 3 :]))
    write(dest / "policy-days.csv", runs)
    write(dest / "policies.csv", summaries)


def summarize(rows):
    """Apply the original gain and protected-tier gates to matched days."""
    lookup = {(r["seed"], r["policy"]): r for r in rows}
    seeds = PLAN["seeds"]
    require(len(rows) == len(lookup) == len(seeds) * len(POLICIES), "Unpaired policy days")
    controls = ("reactive", "static")

    def gap(seed, policy):
        return lookup[seed, "forecast_joint"]["score_pct"] - lookup[seed, policy]["score_pct"]

    def attainment(pool, policy):
        def total(field):
            return sum(lookup[s, policy][f"{pool}_{field}"] for s in seeds)

        return 100 * total("wins") / total("offered")

    margins = {
        pool: min(attainment(pool, "forecast_joint") - attainment(pool, p) for p in controls)
        for pool in ("interactive", "urgent")
    }
    passing = sum(min(gap(s, p) for p in controls) >= PLAN["gain_pp"] for s in seeds)
    scores = {p: median(lookup[s, p]["score_pct"] for s in seeds) for p in POLICIES}
    return [
        dict(
            scenario=rows[0]["scenario"],
            variant=rows[0]["variant"],
            move_slots=rows[0]["move_slots"],
            policy=p,
            median_score_pct=scores[p],
            rank=1 + sum(v > scores[p] + 1e-9 for v in scores.values()),
            forecast_minus_policy_pp=median(gap(s, p) for s in seeds),
            forecast_wins_vs_both=passing,
            forecast_interactive_margin_pp=margins["interactive"],
            forecast_urgent_margin_pp=margins["urgent"],
            forecast_pass=int(passing >= 2 and min(margins.values()) >= -PLAN["protected_loss_pp"]),
        )
        for p in POLICIES
    ]
