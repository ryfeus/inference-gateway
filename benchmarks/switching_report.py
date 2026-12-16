"""Paired CPU replay of the Phase 18C switching limits against frozen baselines."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean, median

from fleet_calibration import need, sha
from fleet_planner import static_plan
from fleet_report import write
from hybrid_planner import CONFIG, CONTROLS, traces
from hybrid_report import REPEATS, audit, fleet_for, score, setup, verify_controls
from planning_report import SECONDS
from planning_workloads import PLAN, POOLS, SLOTS
from switching import (
    FAST,
    POLICIES,
    SCENARIOS,
    SPEC,
    TEST,
    count_events,
    recovered,
    schedule,
    switching_limits,
)

PREVIOUS = Path("results/2026-12-12-simulated-hybrid")
CONTRACT = Path("plans/phase18c-switching.md")
PRIMARY = ("recurring", "shift_6h", "unpredictable")
SEEDS = TEST["seeds"]


def check_inputs():
    meta = json.loads((PREVIOUS / "provenance.json").read_bytes())
    for root, items in ((Path("."), meta["inputs"]), (PREVIOUS, meta["tables"])):
        for path, digest in items.items():
            need(sha(root / path) == digest, f"Phase 18B input changed: {path}")
    prior = set(CONFIG["seeds"]) | set(PLAN["seeds"])
    need(len(SEEDS) == len(set(SEEDS)) == 40 and not prior.intersection(SEEDS), "Reused seed")
    with (PREVIOUS / "days.csv").open() as f:
        prior_digests = {r["demand_sha256"] for r in csv.DictReader(f)}
    for seed in PLAN["seeds"]:
        for opts in PLAN["scenarios"].values():
            prior_digests.add(digest_of(traces(seed, opts)[1]))
    return prior_digests


def digest_of(actual):
    return hashlib.sha256(json.dumps(actual).encode()).hexdigest()


def replay_case(name, options, train, tables, old, output):
    fleet = fleet_for(options)
    totals = {p: [Counter() for _ in POOLS] for p in POLICIES}
    days = []
    seen = set()
    for seed in SEEDS:
        history, actual = traces(seed, options)
        digest = digest_of(actual)
        need(digest not in old and digest not in seen, "Reused demand day")
        seen.add(digest)
        initial, _ = static_plan(history, train, fleet)
        shadow = None
        for policy in POLICIES:
            steps = list(schedule(fleet, history, actual, train, policy))
            moves = audit(fleet, initial, steps)
            if policy == FAST:
                shadow = steps
            if policy == "capped":
                need(shadow is not None, "Missing paired fast policy")
            events = count_events(steps, options, shadow if policy == "capped" else None)
            scores = {}
            orders = []
            for rep in range(REPEATS):
                table = tables[options.get("service", "recurring"), rep]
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
                **events,
                demand_sha256=digest,
            )
            days.append(day)
            record = dict(
                day=day,
                actual=actual,
                steps=[[s.move, *s.ready, s.reactive, s.error] for s in steps],
                cells=orders,
            )
            output.write(
                (json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n").encode()
            )
    tiers = []
    for policy, groups in totals.items():
        for pool, c, ref in zip(POOLS, groups, totals["static"], strict=True):
            need(c["offered"] == ref["offered"] and c["cold"] == ref["cold"], "Unequal offers")
            tiers.append(
                dict(
                    scenario=name,
                    policy=policy,
                    pool=pool,
                    **c,
                    attainment_pct=100 * c["wins"] / c["offered"],
                    useful_s=c["wins"] / (len(SEEDS) * REPEATS * SECONDS),
                )
            )
    return days, tiers


def summarize(name, days, tiers):
    records = {(r["policy"], r["seed"]): r for r in days}
    need(len(records) == len(days) == len(POLICIES) * len(SEEDS), "Missing or duplicate day")
    rates = {(r["policy"], r["pool"]): r["attainment_pct"] for r in tiers}
    ref = "forecast_joint" if name == "recurring" else "reactive"
    summary = []
    for policy in POLICIES:
        group = [records[policy, seed] for seed in SEEDS]
        gaps = {
            base: [r["score_pct"] - records[base, r["seed"]]["score_pct"] for r in group]
            for base in CONTROLS
        }
        retained = sum(
            loss >= -CONFIG["retention_pp"]
            and (name == "recurring" or gain >= CONFIG["disruption_gain_pp"])
            for loss, gain in zip(gaps[ref], gaps["forecast_joint"], strict=True)
        )
        protected = {p: rates[policy, p] - rates[ref, p] for p in ("interactive", "urgent")}
        passed = (
            retained >= TEST["min_days"] and min(protected.values()) >= -CONFIG["protected_loss_pp"]
        )
        bounded = "start" in SCENARIOS[name]
        summary.append(
            dict(
                scenario=name,
                policy=policy,
                median_score_pct=median(r["score_pct"] for r in group),
                **{f"vs_{p}_pp": median(values) for p, values in gaps.items()},
                **{f"{p}_vs_reference_pp": margin for p, margin in protected.items()},
                retained_days=retained if name in PRIMARY else None,
                score_pass=int(passed) if name in PRIMARY and policy not in CONTROLS else None,
                entries=sum(r["entries"] for r in group),
                exits=sum(r["exits"] for r in group),
                suppressed=sum(r["suppressed"] for r in group),
                reactive_pct=100 * mean(r["reactive_slots"] for r in group) / SLOTS,
                median_moves=median(r["moves"] for r in group),
                median_unavailable_h=median(r["unavailable_h"] for r in group),
                already_active=sum(r["active_at_start"] for r in group) if bounded else None,
                detected_days=sum(
                    r["detect_slots"] is not None
                    and r["detect_slots"] <= CONFIG["detect_slots"]
                    and not r["active_at_start"]
                    for r in group
                )
                if bounded
                else None,
                recovered_days=sum(recovered(r) for r in group) if bounded else None,
            )
        )
    return summary


def verdicts(days, summaries):
    rows = {(r["policy"], r["scenario"]): r for r in summaries}
    results = []
    for p in POLICIES:
        if p in CONTROLS:
            continue
        limits = switching_limits(
            [r for r in days if r["scenario"] == "recurring" and r["policy"] == p]
        )
        gates = {f"{name}_pass": rows[p, name]["score_pass"] for name in PRIMARY}
        gates["temporary_pass"] = int(rows[p, "temporary"]["recovered_days"] >= TEST["min_days"])
        passed = all(gates.values()) and limits["count_pass"] and limits["time_pass"]
        results.append(
            dict(policy=p, primary=int(p == FAST), **gates, **limits, overall_pass=int(passed))
        )
    return results


def run(dest):
    old = check_inputs()
    train, tables = setup()
    verified = verify_controls(train, tables)
    dest.mkdir(exist_ok=True, parents=True)
    archive = dest / "decisions.jsonl.gz"
    reports = {"days": [], "tiers": [], "summary": []}
    with (
        archive.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=4) as output,
    ):
        for name, options in SCENARIOS.items():
            days, tiers = replay_case(name, options, train, tables, old, output)
            reports["days"].extend(days)
            reports["tiers"].extend(tiers)
            reports["summary"].extend(summarize(name, days, tiers))
            print(name, len(days), "plans", flush=True)
    reports["verdicts"] = verdicts(reports["days"], reports["summary"])
    for name, records in reports.items():
        write(dest / f"{name}.csv", records)
    sources = [
        CONTRACT,
        SPEC,
        PREVIOUS / "provenance.json",
        Path("benchmarks/switching.py"),
        Path("benchmarks/switching_report.py"),
    ]
    meta = dict(
        phase="18C",
        simulation=True,
        paid_workers=0,
        inputs={str(p): sha(p) for p in sources},
        phase18_matched_intervals=verified,
        prior_days_excluded=len(old),
        policy_days=len(reports["days"]),
        service_orderings_per_day=REPEATS,
        archive_sha256=sha(archive),
        tables={k + ".csv": sha(dest / f"{k}.csv") for k in reports},
    )
    (dest / "provenance.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    run(parser.parse_args().dest)
