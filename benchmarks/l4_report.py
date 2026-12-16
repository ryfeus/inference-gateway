"""Run the CPU-only L4 profile with one host held out at a time."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from statistics import median

import l4_decisions
import validation_planning
from fleet_calibration import Curves, need, rows, sha
from fleet_planner import POLICIES, Fleet
from fleet_report import write
from fleet_sim import Simulation
from hybrid_report import setup
from l4_profile import HOSTS, LEVELS, LIVE, STATES, calibrate
from planning_report import score
from planning_workloads import PLAN, burst, demand
from report import percentile


def forecast_capacity(base, profile, rep, level, state, generation):
    offers = burst(base, "interactive", level, rep, False)
    original = Simulation(base, ["gen"]).run(offers)
    updated = profile.simulate(base, offers, state)
    actual = [
        r
        for r in generation
        if int(r["rep"]) == rep and int(r["level"]) == level and r["state"] == state
    ]
    scores = []
    for r, o in zip(actual, offers, strict=True):
        old, new = original.jobs[o.uid], updated.jobs[o.uid]
        first, completion = float(r["ttft_ms"]), float(r["completion_ms"])
        need(
            r["uid"] == o.uid
            and (first <= o.first_due and completion <= o.due) == bool(int(r["won"])),
            "Measured deadline drift",
        )
        scores.append(
            dict(
                rep=rep,
                level=level,
                state=state,
                uid=o.uid,
                kind=o.kind,
                old_first_ms=old.first - o.at,
                first_ms=new.first - o.at,
                measured_first_ms=first,
                old_completion_ms=old.finish - o.at,
                completion_ms=new.finish - o.at,
                measured_completion_ms=completion,
                old_won=int(old.won),
                won=int(new.won),
                measured_won=int(r["won"]),
            )
        )
    return scores


def service_summary(scores):
    result = []
    for level in LEVELS:
        for state in STATES:
            for kind in ("all", "routing", "interactive"):
                group = [
                    r
                    for r in scores
                    if r["level"] == level and r["state"] == state and kind in ("all", r["kind"])
                ]
                record = dict(level=level, state=state, kind=kind, offered=len(group))
                for prefix in ("old_", "", "measured_"):
                    record[prefix + "wins"] = sum(r[prefix + "won"] for r in group)
                    for metric in ("first_ms", "completion_ms"):
                        record[prefix + "p95_" + metric] = percentile(
                            [r[prefix + metric] for r in group], 0.95
                        )
                result.append(record)
    return result


def planning(dest, training, tables, capacities):
    """Evaluate trained policies on the excluded host at the two measured cells."""
    measured = validation_planning.replacements(capacities)
    days, summaries = [], []
    for scenario in validation_planning.SCENARIOS:
        for state in STATES:
            group = []
            for rep, seed in enumerate(PLAN["seeds"]):
                slots, rates = training[rep, state]
                fleet = Fleet(PLAN["workers"], slots)
                table = tables["recurring", rep].copy()
                for level in LEVELS:
                    key = 0, level, 1, 0
                    cell = measured[rep, level, state]
                    # Both traces fully drained. Preserve the historical burst multiplier.
                    need(
                        table[key]["completed"] == cell["offered"] == table[key]["offered"],
                        "Incomplete generation cell",
                    )
                    table[key] = dict(
                        table[key], wins=cell["wins"], useful_tokens=cell["useful_tokens"]
                    )
                history = [x for d in range(PLAN["history_days"]) for x in demand(seed, d)]
                actual = demand(seed, PLAN["history_days"], **PLAN["scenarios"][scenario])
                for policy in POLICIES:
                    result, tiers, _ = score(fleet, history, actual, rates, table, policy)
                    record = dict(
                        scenario=scenario,
                        variant=state,
                        move_slots=slots,
                        seed=seed,
                        policy=policy,
                        score_pct=result["score_pct"],
                        moves=result["switches"],
                    )
                    for tier in tiers:
                        for field in ("wins", "offered"):
                            record[f"{tier['pool']}_{field}"] = tier[field]
                    group.append(record)
            need(
                len({r["move_slots"] for r in group}) == 1, "Different move intervals across hosts"
            )
            days.extend(group)
            summaries.extend(validation_planning.summarize(group))
    write(dest / "policy-days.csv", days)
    write(dest / "policies.csv", summaries)


def provenance(dest):
    files = [
        LIVE / "provenance.json",
        validation_planning.BASE / "provenance.json",
        l4_decisions.PRIOR / "controls.json",
        l4_decisions.PROBES,
        Path("plans/l4-simulation.md"),
        *(
            Path("benchmarks") / f"{name}.py"
            for name in (
                "l4_profile",
                "l4_decisions",
                "l4_report",
                "hybrid_report",
                "tail_model",
                "tail_report",
                "tail_cases",
                "validation_planning",
                "validation_service",
            )
        ),
    ]
    outputs = (
        "offers.csv",
        "service.csv",
        "profiles.json",
        "decision-errors.csv",
        "planner/policies.csv",
        "planner/policy-days.csv",
    )
    return dict(
        mode="Offline exploratory replay of published L4 measurements",
        generation="Exclude one host at a time from service and move calibration",
        decisions="Isolated local probes and historical Phase 13 admission delays",
        inputs={str(p): sha(p) for p in files},
        outputs={name: sha(dest / name) for name in outputs},
    )


def replay(dest):
    need(
        not (dest / "provenance.json").exists() or (dest / "profiles.json").exists(),
        "Choose a separate L4 simulation output directory",
    )
    hashes = json.loads((LIVE / "provenance.json").read_bytes())["published_sha256"]
    for name in ("moves.csv", "generation.csv", "predictions.csv", "capacity.csv"):
        need(sha(LIVE / name) == hashes[name], f"Phase 22 input drift: {name}")
    dest.mkdir(exist_ok=True, parents=True)
    base = Curves()
    generation, moves = rows(LIVE / "generation.csv"), rows(LIVE / "moves.csv")
    baseline, tables = setup()
    profiles, training, scores = {}, {}, []
    for rep in (*HOSTS, None):
        profile = calibrate(base, generation, moves, holdout=rep)
        profiles["all" if rep is None else f"without_{rep}"] = asdict(profile)
        if rep is None:
            continue
        for state in STATES:
            training[rep, state] = profile.move_slots, profile.training_rates(base, state, baseline)
            for level in LEVELS:
                scores.extend(forecast_capacity(base, profile, rep, level, state, generation))
    capacities = []
    for r in rows(LIVE / "capacity.csv"):
        cell = {k: int(r[k]) for k in ("rep", "level", "wins", "offered", "useful_tokens")}
        cell["state"] = r["state"]
        group = [s for s in scores if all(s[k] == cell[k] for k in ("rep", "level", "state"))]
        need(
            len(group) == cell["offered"]
            and sum(s["measured_won"] for s in group) == cell["wins"]
            and sum(s["old_won"] for s in group) == int(r["simulated_wins"]),
            "Historical capacity drift",
        )
        capacities.append(cell)
    (dest / "profiles.json").write_text(json.dumps(profiles, indent=2, allow_nan=False) + "\n")
    write(dest / "offers.csv", scores)
    summary = service_summary(scores)
    write(dest / "service.csv", summary)
    for r in summary:
        if r["kind"] == "all":
            print(
                r["level"] * 4,
                r["state"],
                "old, updated, measured wins:",
                r["old_wins"],
                r["wins"],
                r["measured_wins"],
                "of",
                r["offered"],
            )
    decisions = l4_decisions.compare()
    write(dest / "decision-errors.csv", decisions)
    for subset in (("tie",), ("early", "late"), ("omit",)):
        group = [r for r in decisions if r["condition"] in subset]
        print(
            "/".join(subset),
            "scheduled and historical-lag median p95 errors:",
            *(f"{median(r[k] for r in group):.2f}%" for k in ("scheduled_ape", "lag_ape")),
        )
    planner = dest / "planner"
    planner.mkdir(exist_ok=True)
    planning(planner, training, tables, capacities)
    (dest / "provenance.json").write_text(json.dumps(provenance(dest), indent=2) + "\n")
    for r in rows(planner / "policies.csv", policy="reactive"):
        print(
            r["scenario"],
            r["variant"],
            "forecast minus reactive (pp):",
            round(float(r["forecast_minus_policy_pp"]), 2),
            "pass:",
            r["forecast_pass"],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    replay(parser.parse_args().dest)
