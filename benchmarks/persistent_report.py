"""Phase 18D. Paired changes to a recurring day, with no planner changes."""

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path
from statistics import mean, median

from fleet_calibration import need, sha
from fleet_planner import static_plan
from fleet_report import write
from hybrid_planner import CONFIG, CONTROLS, traces
from hybrid_report import REPEATS, audit, fleet_for, score, setup, verify_controls
from planning_workloads import PLAN, POOLS, SLOTS
from switching import TEST, count_events, recovered, schedule
from switching_report import check_inputs, digest_of

SPEC = Path("experiments/persistent.json")
CONTRACT = Path("plans/phase18d-persistent.md")
PRIOR = Path("results/2026-12-12-simulated-switching")
DESIGN = json.loads(SPEC.read_bytes())
SEEDS = DESIGN["seeds"]
POLICIES = (*CONTROLS, "hybrid", "fast", DESIGN["candidate"])
CHANGES = DESIGN["primary"] | DESIGN["sensitivity"]
MIN_DAYS = TEST["min_days"]


def prior_days():
    meta = json.loads((PRIOR / "provenance.json").read_bytes())
    for root, items in ((Path("."), meta["inputs"]), (PRIOR, meta["tables"])):
        for path, digest in items.items():
            need(sha(root / path) == digest, f"Phase 18C input changed: {path}")
    prior = set(PLAN["seeds"] + CONFIG["seeds"] + TEST["seeds"])
    need(len(set(SEEDS)) == len(SEEDS) == 40 and prior.isdisjoint(SEEDS), "Reused seed")
    old = check_inputs()
    with (PRIOR / "days.csv").open() as f:
        old.update(r["demand_sha256"] for r in csv.DictReader(f))
    return old


def perturb(base, start, end, delta):
    need(len(base) == SLOTS and 0 <= start < end <= SLOTS, "Invalid interval")
    need(
        len(delta) == len(POOLS) and any(delta) and all(type(v) is int for v in delta),
        "Invalid change",
    )
    actual = list(base)
    for t in range(start, end):
        levels = tuple(x + d for x, d in zip(base[t], delta, strict=True))
        need(all(x in PLAN["levels"] for x in levels), "Shift outside service table")
        actual[t] = levels
    return actual


def response(flags, baseline, start, end):
    """Distinguish a new alarm from noise in the same two decisions on the paired day."""
    need(
        len(flags) == len(baseline) and flags[: start + 1] == baseline[: start + 1],
        "Changed decision before observation",
    )

    def first_entry(values):
        if values[start]:
            return None
        return next((i - start for i in range(start + 1, end) if values[i]), None)

    delay = first_entry(flags)
    natural = first_entry(baseline)
    early = delay is not None and delay <= CONFIG["detect_slots"]
    coincident = early and natural is not None and natural <= CONFIG["detect_slots"]
    active = sum(flags[start:end])
    covered = 100 * active >= DESIGN["min_coverage_pct"] * (end - start)
    back = None
    if delay is not None and flags[end - 1]:
        back = next((i - end for i in range(end, len(flags)) if not flags[i]), None)
    timely = back is not None and back <= CONFIG["recover_slots"]
    return dict(
        active_at_start=int(flags[start]),
        detect_slots=delay,
        return_slots=back,
        raw_early=int(early),
        coincident=int(coincident),
        window_active=active,
        enough_coverage=int(covered),
        response_ok=int(early and not coincident and covered and timely),
    )


def evaluate(name, train, tables, old, baseline, archive):
    spec = CHANGES.get(name)
    opts = {} if spec else CONFIG["scenarios"][name]
    fleet = fleet_for(opts)
    scopes = {"day": slice(None)}
    if spec:
        scopes["window"] = slice(spec["start"], spec["end"])
    totals = {(scope, p): [Counter() for _ in POOLS] for scope in scopes for p in POLICIES}
    days, events = [], []
    seen = set()
    for seed in SEEDS:
        history, base = traces(seed, opts)
        actual = perturb(base, **spec) if spec else base
        digest = digest_of(actual)
        need(digest not in old and digest not in seen, "Duplicate demand trace")
        seen.add(digest)
        initial, _ = static_plan(history, train, fleet)
        for policy in POLICIES:
            steps = list(schedule(fleet, history, actual, train, policy))
            moves = audit(fleet, initial, steps)
            flags = [s.reactive for s in steps]
            key = dict(scenario=name, seed=seed, policy=policy)
            if name == "recurring":
                baseline[seed, policy] = steps
            if spec:
                original = baseline[seed, policy]
                upto = spec["start"] + 1
                need(steps[:upto] == original[:upto], "Unpaired assignment before observation")
                evidence = response(
                    flags, [s.reactive for s in original], spec["start"], spec["end"]
                )
                events.append(dict(**key, **evidence))
            clock = count_events(steps, opts)
            orders = []
            scores = {}
            for scope, period in scopes.items():
                values = []
                for rep in range(REPEATS):
                    value, ids = score(
                        steps[period],
                        actual[period],
                        tables["recurring", rep],
                        totals[scope, policy],
                    )
                    values.append(value)
                    if scope == "day":
                        orders.append(ids)
                    else:
                        need(ids == orders[rep][period], "Window layout changed")
                scores[scope] = mean(values)
            day = dict(
                **key,
                demand_sha256=digest,
                day_pct=scores["day"],
                window_pct=scores.get("window"),
                **moves,
                entries=clock["entries"],
                exits=clock["exits"],
                reactive_slots=sum(flags),
                recovered=int(recovered(clock)) if name == "temporary" else None,
            )
            days.append(day)
            record = dict(
                day=day,
                actual=actual,
                steps=[[s.move, *s.ready, s.reactive, s.error] for s in steps],
                cells=orders,
            )
            archive.write(
                (json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n").encode()
            )
    tiers = []
    for (scope, policy), groups in totals.items():
        for pool, c, ref in zip(POOLS, groups, totals[scope, "static"], strict=True):
            need(c["offered"] == ref["offered"] and c["cold"] == ref["cold"], "Unmatched offers")
            tiers.append(
                dict(
                    scenario=name,
                    scope=scope,
                    policy=policy,
                    pool=pool,
                    **c,
                    attainment_pct=100 * c["wins"] / c["offered"],
                )
            )
    return days, tiers, events


def summarize(name, days, tiers, events):
    paired = {(r["policy"], r["seed"]): r for r in days}
    need(len(days) == len(paired) == len(POLICIES) * len(SEEDS), "Invalid day count")
    scope = "window" if name in CHANGES else "day"
    field = f"{scope}_pct"
    rates = {(r["policy"], r["pool"]): r["attainment_pct"] for r in tiers if r["scope"] == scope}
    ref = "forecast_joint" if name == "recurring" else "reactive"
    for policy in POLICIES:
        group = [paired[policy, seed] for seed in SEEDS]
        samples = [r for r in events if r["policy"] == policy]
        gaps = {p: [r[field] - paired[p, r["seed"]][field] for r in group] for p in CONTROLS}
        retained = sum(
            a >= -CONFIG["retention_pp"]
            and (name not in ("shift_6h", "unpredictable") or b >= CONFIG["disruption_gain_pp"])
            for a, b in zip(gaps[ref], gaps["forecast_joint"], strict=True)
        )
        protected = {p: rates[policy, p] - rates[ref, p] for p in ("interactive", "urgent")}
        service = retained >= MIN_DAYS and min(protected.values()) >= -CONFIG["protected_loss_pp"]
        verdict = {}
        if samples:
            need(len(samples) == len(SEEDS), "Missing response")
            width = CHANGES[name]["end"] - CHANGES[name]["start"]
            raw = sum(r["raw_early"] for r in samples)
            coincident = sum(r["coincident"] for r in samples)
            met = sum(r["response_ok"] for r in samples)
            verdict = dict(
                already_active=sum(r["active_at_start"] for r in samples),
                no_entry=sum(
                    not r["active_at_start"] and r["detect_slots"] is None for r in samples
                ),
                raw_early=raw,
                coincident=coincident,
                early_days=raw - coincident,
                coverage_pct=100 * mean(r["window_active"] for r in samples) / width,
                covered_days=sum(r["enough_coverage"] for r in samples),
                response_days=met,
                response_pass=int(met >= MIN_DAYS),
            )
        yield dict(
            scenario=name,
            policy=policy,
            scope=scope,
            score_pct=median(r[field] for r in group),
            **{f"vs_{p}_pp": median(vals) for p, vals in gaps.items()},
            day_vs_reactive_pp=median(
                r["day_pct"] - paired["reactive", r["seed"]]["day_pct"] for r in group
            ),
            **{f"{p}_vs_ref_pp": value for p, value in protected.items()},
            retained_days=retained,
            service_pass=int(service) if name != "temporary" else None,
            median_moves=median(r["moves"] for r in group),
            median_unavailable_h=median(r["unavailable_h"] for r in group),
            entries=sum(r["entries"] for r in group),
            day_reactive_pct=100 * mean(r["reactive_slots"] for r in group) / SLOTS,
            recovery_days=sum(r["recovered"] for r in group) if name == "temporary" else None,
            **verdict,
        )


def gates(days, summary):
    for policy in POLICIES:
        if policy in CONTROLS:
            continue
        rows = {r["scenario"]: r for r in summary if r["policy"] == policy}
        stable = [r for r in days if r["policy"] == policy and r["scenario"] == "recurring"]
        quiet = sum(r["entries"] <= TEST["max_entries_per_day"] for r in stable)
        controls = all(
            rows[k]["service_pass"] for k in ("recurring", "shift_6h", "unpredictable")
        ) and (
            rows["temporary"]["recovery_days"] >= MIN_DAYS
            and quiet >= TEST["min_quiet_days"]
            and rows["recurring"]["day_reactive_pct"] <= TEST["max_reactive_pct"]
        )
        response_cases = sum(rows[k]["response_pass"] for k in DESIGN["primary"])
        service_cases = sum(rows[k]["service_pass"] for k in DESIGN["primary"])
        yield dict(
            policy=policy,
            primary=int(policy == DESIGN["candidate"]),
            quiet_days=quiet,
            prior_controls_pass=int(controls),
            response_cases=response_cases,
            service_cases=service_cases,
            overall_pass=int(
                controls and response_cases == service_cases == len(DESIGN["primary"])
            ),
        )


def run(dest):
    old = prior_days()
    train, tables = setup()
    verified = verify_controls(train, tables)
    dest.mkdir(exist_ok=True, parents=True)
    archive = dest / "decisions.jsonl.gz"
    baseline = {}
    reports = {"days": [], "tiers": [], "events": [], "summary": []}
    with (
        archive.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=4) as output,
    ):
        for name in (*DESIGN["controls"], *CHANGES):
            days, tiers, events = evaluate(name, train, tables, old, baseline, output)
            reports["days"].extend(days)
            reports["tiers"].extend(tiers)
            reports["events"].extend(events)
            reports["summary"].extend(summarize(name, days, tiers, events))
            print(name, len(days), "plans", flush=True)
    reports["verdicts"] = list(gates(reports["days"], reports["summary"]))
    # Day controls and injected windows have different response fields.
    columns = list(reports["summary"][-1])
    reports["summary"] = [{k: r.get(k) for k in columns} for r in reports["summary"]]
    for name, rows in reports.items():
        write(dest / f"{name}.csv", rows)
    sources = [CONTRACT, SPEC, PRIOR / "provenance.json", Path("benchmarks/persistent_report.py")]
    meta = dict(
        phase="18D",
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
