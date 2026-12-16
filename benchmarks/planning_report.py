"""Phase 18 paired policy scores, forecast errors and counterfactual worker budgets."""

import argparse
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path
from statistics import mean, median

import planning_workloads as workloads
from fleet_calibration import CFG, SOURCES, Curves, need, sha
from fleet_planner import POLICIES, WEIGHTS, Fleet, forecast, rates_for, replay
from fleet_report import write
from planning_workloads import INTERVAL, PLAN, POOLS, SLOTS, SPEC, demand, layouts, load_bursts
from report import percentile

DESIGN = Path("plans/phase18-fleet-planning.md")
SECONDS = INTERVAL * SLOTS
TOTALS = (
    "offered",
    "completed",
    "wins",
    "rejected",
    "expired",
    "withdrawn",
    "timeout",
    "capacity",
    "cold",
    "cold_ok",
    "useful_tokens",
    "transferred",
    "busy_ms",
)


def audit(directory, archive, rows):
    """Reconstruct each matched burst, rescore all outcome references and verify coverage."""
    fit = Curves()
    scenarios = dict(workloads.variants())
    templates = {}
    seen = set()
    count = 0
    with gzip.open(archive, "rt") as f:
        for index, (line, row) in enumerate(zip(f, rows, strict=True)):
            cell, events = json.loads(line)
            v, rep, pool, level, n, k = (
                row[key] for key in ("variant", "repeat", "pool", "level", "workers", "split")
            )
            key = (v, rep, pool, level)
            need(
                index == cell == row["cell"] and (*key, n, k) not in seen,
                "Duplicate or missing cell",
            )
            seen.add((*key, n, k))
            if key not in templates:
                offers = workloads.burst(
                    fit, pool, level, rep, v == "train", scenarios[v].get("jitter_ms", 0)
                )
                templates[key] = offers, hashlib.sha256(repr(offers).encode()).hexdigest()
            offers, digest = templates[key]
            need(row["input_sha"] == digest, "Changed burst")
            need(
                row["bursts"] * PLAN["burst_seconds"][POOLS.index(pool)] == INTERVAL
                and row["drain_ms"] * row["bursts"] <= 1000 * INTERVAL,
                "Unfinished wave",
            )
            outcomes = Counter()
            for event, r in zip(events, offers, strict=True):
                uid, status, start, first, end, _, worker, _, won = event
                need(
                    uid == r.uid
                    and 0 <= worker < n
                    and r.at <= end <= row["drain_ms"] + 1e-6
                    and (start is None or r.at <= start <= end),
                    "Invalid job or clock",
                )
                valid = status == "ok"
                if r.model == "gen" and valid:
                    need(first is not None and r.at <= first <= end, "Missing first token")
                expected = (
                    valid
                    and r.correct
                    and end - r.at <= r.due
                    and (r.model != "gen" or first - r.at <= r.first_due)
                )
                need(won == expected, "Bad deadline accounting")
                if r.kind == "cold":
                    outcomes["cold"] += 1
                    outcomes["cold_ok"] += valid
                else:
                    outcomes["offered"] += 1
                    outcomes["completed" if valid else status] += 1
                    outcomes["wins"] += expected
                    outcomes["useful_tokens"] += r.output * expected
                count += 1
            need(all(outcomes[k] == row[k] for k in TOTALS[:-2]), "Outcome totals changed")
    expected = product(scenarios, range(len(PLAN["seeds"])), POOLS, PLAN["levels"])
    valid = list(layouts(PLAN["workers"] - 3))
    need(seen == {(*key, n, k) for key in expected for n, k in valid}, "Incomplete service matrix")
    calibration = {digest for key, (_, digest) in templates.items() if key[0] == "train"}
    need(
        not any(
            digest in calibration for key, (_, digest) in templates.items() if key[0] != "train"
        ),
        "Repeated calibration ordering",
    )
    reference = Path("results/2026-12-11-simulated-fleet/validation.csv")
    need(sha(reference) == sha(directory / "validation.csv"), "Validation mismatch")
    return count


def forecast_errors(history, actual):
    result = []
    for seasonal in (False, True):
        past = list(history)
        errors = defaultdict(list)
        for t, levels in enumerate(actual):
            prediction = forecast(past, min(len(actual) - t, PLAN["lookahead"]), seasonal)
            for lead, values in enumerate(prediction):
                for i, p in enumerate(values):
                    observed = actual[t + lead][i]
                    errors[i, lead].append((abs(observed - p), observed))
            past.append(levels)
        for (i, lead), pairs in errors.items():
            result.append(
                dict(
                    method="seasonal" if seasonal else "persistence",
                    pool=POOLS[i],
                    lead_min=lead * INTERVAL // 60,
                    intervals=len(pairs),
                    absolute_error=sum(x for x, _ in pairs),
                    actual=sum(y for _, y in pairs),
                    wape_pct=100 * sum(x for x, _ in pairs) / sum(y for _, y in pairs),
                )
            )
    return result


def score(fleet, history, actual, train, table, policy):
    observed = {key: r["wins"] / r["offered"] for key, r in table.items()}
    schedule = replay(fleet, history, actual, train, observed, policy)
    steps = []
    totals = [Counter() for _ in POOLS]
    estimates = []
    for t, ((ready, delta, layout), levels) in enumerate(zip(schedule, actual, strict=True)):
        row = dict(
            slot=t,
            gen_ready=ready[0],
            dec_ready=ready[1],
            move_to_gen=delta,
            switching=fleet.size - sum(ready),
            idle=sum(ready) - sum(n for n, _ in layout),
        )
        values = []
        for i, ((n, k), level) in enumerate(zip(layout, levels, strict=True)):
            key = i, level, n, k
            burst = table[key]
            row[POOLS[i]] = burst["cell"]
            for metric in TOTALS:
                totals[i][metric] += burst[metric] * burst["bursts"]
            totals[i]["worker_slots"] += n
            totals[i]["split_slots"] += int(k > 0)
            totals[i]["stage1_slots"] += k
            totals[i]["stage2_slots"] += n - k if k else 0
            values.append(observed[key] * WEIGHTS[i])
            estimates.append(abs(train[key] - observed[key]))
        steps.append(dict(**row, score_pct=100 * sum(values) / sum(WEIGHTS)))
    moves = sum(abs(s["move_to_gen"]) for s in steps)
    unavailable = sum(s["switching"] for s in steps)
    idle = sum(s["idle"] for s in steps)
    need(
        unavailable == moves * fleet.delay
        and unavailable + idle + sum(group["worker_slots"] for group in totals)
        == fleet.size * SLOTS,
        "Unreconciled worker-hours",
    )
    by_pool = []
    for pool, group in zip(POOLS, totals, strict=True):
        need(
            group["offered"]
            == sum(
                group[k]
                for k in ("completed", "withdrawn", "timeout", "rejected", "expired", "capacity")
            ),
            "Lost offer",
        )
        by_pool.append(
            dict(
                pool=pool,
                **group,
                attainment_pct=100 * group["wins"] / group["offered"],
                useful_s=group["wins"] / SECONDS,
                useful_tokens_s=group["useful_tokens"] / SECONDS,
            )
        )
    score_values = [s["score_pct"] for s in steps]
    rates = [row["attainment_pct"] for row in by_pool]
    summary = dict(
        score_pct=mean(score_values),
        low_p05_pct=percentile(score_values, 0.05),
        switches=moves,
        unavailable_h=unavailable * INTERVAL / 3600,
        idle_h=idle * INTERVAL / 3600,
        worker_h=fleet.size * SECONDS / 3600,
        historical_usd=fleet.size * SECONDS / 3600 * CFG["usd_per_worker_hour"],
        service_mae_pp=100 * mean(estimates),
        jain=sum(rates) ** 2 / (len(rates) * sum(r * r for r in rates)) if any(rates) else 0,
    )
    return summary, by_pool, steps


def compare(runs, pools):
    rows = []
    for name in PLAN["scenarios"]:
        values = {(r["policy"], r["seed"]): r for r in runs if r["scenario"] == name}

        def gap(policy, seed, values=values):
            return values["forecast_joint", seed]["score_pct"] - values[policy, seed]["score_pct"]

        def pooled(policy, pool, name=name):
            group = [
                r for r in pools if (r["scenario"], r["policy"], r["pool"]) == (name, policy, pool)
            ]
            return 100 * sum(r["wins"] for r in group) / sum(r["offered"] for r in group)

        baselines = ("static", "reactive")
        margins = [
            min(pooled("forecast_joint", pool) - pooled(p, pool) for p in baselines)
            for pool in (POOLS[0], POOLS[2])
        ]
        paired = [min(gap(p, seed) for p in baselines) for seed in PLAN["seeds"]]
        gains = {p: median(gap(p, s) for s in PLAN["seeds"]) for p in POLICIES}
        need(
            all(
                values["oracle", s]["score_pct"] + 1e-7 >= values[p, s]["score_pct"]
                for p, s in product(POLICIES, PLAN["seeds"])
            ),
            "Exceeded offline bound",
        )
        passes = sum(delta >= PLAN["gain_pp"] for delta in paired)
        benefit = sum(gap("fixed_models", s) >= PLAN["gain_pp"] for s in PLAN["seeds"])
        rows.append(
            dict(
                scenario=name,
                **{f"vs_{p}_pp": value for p, value in gains.items() if p != "forecast_joint"},
                wins_vs_both=passes,
                interactive_margin_pp=margins[0],
                urgent_margin_pp=margins[1],
                threshold_met=int(passes >= 2 and min(margins) >= -PLAN["protected_loss_pp"]),
                movement_wins=benefit,
                movement_met=int(benefit >= 2),
                lost_to_control=int(min(gains[p] for p in baselines) < 0),
            )
        )
    return rows


def analyze(directory, archive):
    rows = load_bursts(directory)
    count = audit(directory, archive, rows)
    print("Verified", count, "outcomes", flush=True)
    train = rates_for([r for r in rows if r["variant"] == "train"])
    tables = defaultdict(dict)
    for r in rows:
        key = POOLS.index(r["pool"]), r["level"], r["workers"], r["split"]
        tables[r["variant"], r["repeat"]][key] = r
    runs, classes, errors, timeline = [], [], [], []
    for scenario, opts in PLAN["scenarios"].items():
        fleet = Fleet(
            opts.get("workers", PLAN["workers"]),
            opts.get("switch_intervals", PLAN["switch_intervals"]),
        )
        for rep, seed in enumerate(PLAN["seeds"]):
            history = [row for day in range(PLAN["history_days"]) for row in demand(seed, day)]
            actual = demand(
                seed, PLAN["history_days"], opts.get("shift", 0), opts.get("random_blocks", False)
            )
            info = dict(scenario=scenario, seed=seed)
            errors.extend(dict(**info, **r) for r in forecast_errors(history, actual))
            variant = scenario if (scenario, rep) in tables else "recurring"
            table = tables[variant, rep]
            reference = None
            for policy in POLICIES:
                summary, tiers, steps = score(fleet, history, actual, train, table, policy)
                offers = [(r["offered"], r["cold"]) for r in tiers]
                if reference is None:
                    reference = offers
                need(offers == reference, "Unpaired demand")
                run = dict(**info, policy=policy)
                runs.append(dict(**run, **summary))
                classes.extend(dict(**run, **r) for r in tiers)
                timeline.extend(dict(**run, **r) for r in steps)
        print(scenario, len(runs), "policy-days", flush=True)
    for name, records in [
        ("runs", runs),
        ("tiers", classes),
        ("forecast", errors),
        ("comparison", compare(runs, classes)),
        ("timeline", timeline),
    ]:
        write(directory / f"{name}.csv", records)
    sources = [
        *SOURCES,
        DESIGN,
        SPEC,
        Path("results/2026-12-11-simulated-fleet/validation.csv"),
        *(
            Path("benchmarks") / (f + ".py")
            for f in (
                "fleet_sim",
                "fleet_report",
                "fleet_workloads",
                "fleet_calibration",
                "fleet_planner",
                "planning_workloads",
                "planning_report",
                "dispatch_cases",
                "overload",
                "trace_cases",
                "decision_cases",
                "report",
            )
        ),
    ]
    info = dict(
        phase=18,
        simulated=True,
        paid_workers=0,
        inputs={str(p): sha(p) for p in sources},
        service_cells=len(rows),
        archived_burst_outcomes=count,
        archive_sha256=sha(archive),
        policy_days=len(runs),
        intervals=len(timeline),
        tables={
            f"{name}.csv": sha(directory / f"{name}.csv")
            for name in (
                "bursts",
                "comparison",
                "forecast",
                "runs",
                "tiers",
                "timeline",
                "validation",
            )
        },
    )
    (directory / "provenance.json").write_text(json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--reuse-bursts", action="store_true")
    args = parser.parse_args()
    if not args.reuse_bursts:
        workloads.replay(args.dest, args.archive)
    analyze(args.dest, args.archive)
