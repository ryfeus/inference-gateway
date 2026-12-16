"""Phase 18E. Causal CPU replay of signed tier errors against the frozen fleet controls."""

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path
from statistics import mean, median

import persistent_report as previous
from fleet_calibration import need, sha
from fleet_planner import static_plan
from fleet_report import write
from hybrid_planner import CONFIG, CONTROLS
from hybrid_report import REPEATS, audit, fleet_for, score, setup, verify_controls
from planning_workloads import INTERVAL, PLAN, POOLS, SLOTS
from switching import SCENARIOS, TEST, count_events, recovered
from switching_report import digest_of
from tier_errors import CANDIDATE, CHANGES, DESIGN, NOISE, SPEC, demand_pair, plan, probe

CONTRACT = Path("plans/phase18e-tier-errors.md")
PRIOR = Path("results/2026-12-12-simulated-persistent")
SEEDS = DESIGN["seeds"]
POLICIES = DESIGN["policies"]
CONTROLS_18D = previous.DESIGN["controls"]
PRIMARY = previous.DESIGN["primary"]
CASES = (*CONTROLS_18D, *DESIGN["additional_controls"], *CHANGES, *NOISE["patterns"])
MIN_DAYS = TEST["min_days"]


def check_inputs():
    meta = json.loads((PRIOR / "provenance.json").read_bytes())
    for root, items in ((Path("."), meta["inputs"]), (PRIOR, meta["tables"])):
        for path, digest in items.items():
            need(sha(root / path) == digest, f"Phase 18D input changed: {path}")
    old = previous.prior_days()
    with (PRIOR / "days.csv").open() as f:
        old.update(r["demand_sha256"] for r in csv.DictReader(f))
    earlier = PLAN["seeds"] + CONFIG["seeds"] + TEST["seeds"] + previous.SEEDS
    need(len(set(SEEDS)) == len(SEEDS) == 40 and set(SEEDS).isdisjoint(earlier), "Reused seed")
    need(
        len(POLICIES) == len(set(POLICIES))
        and set(POLICIES) == {*CONTROLS, *CONFIG["rules"], "capped", "selective", CANDIDATE},
        "Policy inventory",
    )
    need(len(CASES) == len(set(CASES)) and REPEATS == 3, "Invalid trial matrix")
    return old


def intervals(name):
    result = {"day": slice(0, SLOTS)}
    spec = NOISE if name in NOISE["patterns"] else CHANGES.get(name)
    if spec:
        result["window"] = slice(spec["start"], spec["end"])
    return result


class TrialDays:
    """A recurring day may already be flat in the exact hours of the matched probe."""

    def __init__(self, prior):
        self.prior = prior
        self.offers = {}
        self.pairs = set()

    def register(self, name, seed, history, actual):
        digest = digest_of(actual)
        pair = (digest_of(history), digest)
        need(digest not in self.prior and pair not in self.pairs, "Repeated demand trace")
        if digest in self.offers:
            need(
                name == "flat" and self.offers[digest] == ("recurring", seed),
                "Unrelated duplicate day",
            )
        self.pairs.add(pair)
        self.offers[digest] = (name, seed)
        return pair


def evaluate(name, train, tables, seen, baseline, output):
    opts = SCENARIOS.get(name, {})
    fleet = fleet_for(opts)
    scopes = intervals(name)
    totals = {(scope, p): [Counter() for _ in POOLS] for scope in scopes for p in POLICIES}
    days, events, alarms = [], [], []
    for seed in SEEDS:
        history, actual = demand_pair(seed, name)
        history_digest, digest = seen.register(name, seed, history, actual)
        initial, _ = static_plan(history, train, fleet)
        shadow = None
        for policy in POLICIES:
            steps = list(plan(fleet, history, actual, train, policy))
            moves = audit(fleet, initial, steps)
            if policy == "fast":
                shadow = steps
            if policy == "capped":
                need(shadow is not None, "Missing uncapped control")
            clock = count_events(steps, opts, shadow if policy == "capped" else None)
            key = dict(scenario=name, seed=seed, policy=policy)
            flags = [s.reactive for s in steps]
            if name in ("recurring", "flat"):
                baseline[name, seed, policy] = steps
            if "window" in scopes:
                period = scopes["window"]
                ref = "recurring" if name in CHANGES else "flat"
                original = baseline[ref, seed, policy]
                upto = period.start + 1
                need(steps[:upto] == original[:upto], "Unpaired decision before observation")
                normal = [s.reactive for s in original]
                if name in CHANGES:
                    event = previous.response(flags, normal, period.start, period.stop)
                    events.append(dict(**key, **event, active_last=int(flags[period.stop - 1])))
                else:
                    alarms.append(dict(**key, **probe(flags, normal)))
            orders, scores = [], {}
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
                        need(ids == orders[rep][period], "Window changed the schedule")
                scores[scope] = mean(values)
            days.append(
                dict(
                    **key,
                    history_sha256=history_digest,
                    demand_sha256=digest,
                    day_pct=scores["day"],
                    window_pct=scores.get("window"),
                    **moves,
                    **clock,
                    recovered=int(recovered(clock)) if "start" in opts else None,
                )
            )
            record = dict(
                day=days[-1],
                actual=actual,
                cells=orders,
                steps=[[s.move, *s.ready, s.reactive, s.error] for s in steps],
            )
            if policy == CANDIDATE:
                record["runs"] = [[s.lengths, s.totals] for s in steps]
            output.write(
                (json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n").encode()
            )
    tiers = []
    for (scope, policy), groups in totals.items():
        period = scopes[scope]
        elapsed = (period.stop - period.start) * INTERVAL * REPEATS * len(SEEDS)
        for pool, c, ref in zip(POOLS, groups, totals[scope, "static"], strict=True):
            need(c["offered"] == ref["offered"] and c["cold"] == ref["cold"], "Unpaired offers")
            tiers.append(
                dict(
                    scenario=name,
                    scope=scope,
                    policy=policy,
                    pool=pool,
                    **c,
                    attainment_pct=100 * c["wins"] / c["offered"],
                    useful_s=c["wins"] / elapsed,
                )
            )
    return days, tiers, events, alarms


def summarize(name, days, tiers, events):
    paired = {(r["policy"], r["seed"]): r for r in days}
    need(len(days) == len(paired) == len(SEEDS) * len(POLICIES), "Invalid day count")
    scope = "window" if "window" in intervals(name) else "day"
    rates = {(r["policy"], r["pool"]): r["attainment_pct"] for r in tiers if r["scope"] == scope}
    ref = "forecast_joint" if name == "recurring" else "reactive"
    for policy in POLICIES:
        group = [paired[policy, seed] for seed in SEEDS]
        gaps = {
            p: [d[f"{scope}_pct"] - paired[p, d["seed"]][f"{scope}_pct"] for d in group]
            for p in CONTROLS
        }
        retained = sum(
            a >= -CONFIG["retention_pp"]
            and (name not in ("shift_6h", "unpredictable") or b >= CONFIG["disruption_gain_pp"])
            for a, b in zip(gaps[ref], gaps["forecast_joint"], strict=True)
        )
        protected = {k: rates[policy, k] - rates[ref, k] for k in ("interactive", "urgent")}
        service = retained >= MIN_DAYS and min(protected.values()) >= -CONFIG["protected_loss_pp"]
        evidence = {}
        if name in CHANGES:
            samples = [e for e in events if e["policy"] == policy]
            need(len(samples) == len(SEEDS), "Missing event")
            width = CHANGES[name]["end"] - CHANGES[name]["start"]
            met = sum(e["response_ok"] for e in samples)
            evidence = dict(
                already_active=sum(e["active_at_start"] for e in samples),
                no_entry=sum(
                    not e["active_at_start"] and e["detect_slots"] is None for e in samples
                ),
                raw_early=sum(e["raw_early"] for e in samples),
                coincident=sum(e["coincident"] for e in samples),
                early_days=sum(e["raw_early"] - e["coincident"] for e in samples),
                coverage_pct=100 * mean(e["window_active"] for e in samples) / width,
                covered_days=sum(e["enough_coverage"] for e in samples),
                active_last_days=sum(e["active_last"] for e in samples),
                response_days=met,
                response_pass=int(met >= MIN_DAYS),
            )
        yield dict(
            scenario=name,
            policy=policy,
            scope=scope,
            score_pct=median(r[f"{scope}_pct"] for r in group),
            **{f"vs_{p}_pp": median(gap) for p, gap in gaps.items()},
            day_vs_reactive_pp=median(
                d["day_pct"] - paired["reactive", d["seed"]]["day_pct"] for d in group
            ),
            **{f"{p}_vs_ref_pp": v for p, v in protected.items()},
            retained_days=retained,
            service_pass=int(service)
            if name in CHANGES or name in ("recurring", "shift_6h", "unpredictable")
            else None,
            median_moves=median(d["moves"] for d in group),
            median_unavailable_h=median(d["unavailable_h"] for d in group),
            entries=sum(d["entries"] for d in group),
            exits=sum(d["exits"] for d in group),
            day_reactive_pct=100 * mean(d["reactive_slots"] for d in group) / SLOTS,
            recovery_days=sum(d["recovered"] for d in group)
            if group[0]["recovered"] is not None
            else None,
            **evidence,
        )


def verdicts(days, summary):
    for policy in POLICIES:
        if policy in CONTROLS:
            continue
        rows = {r["scenario"]: r for r in summary if r["policy"] == policy}
        stable = [d for d in days if d["scenario"] == "recurring" and d["policy"] == policy]
        need(sorted(r["seed"] for r in stable) == sorted(SEEDS), "Incomplete recurring days")
        quiet = sum(d["entries"] <= TEST["max_entries_per_day"] for d in stable)
        slots = sum(d["reactive_slots"] for d in stable)
        controls = dict(
            recurring_pass=rows["recurring"]["service_pass"],
            shift_pass=rows["shift_6h"]["service_pass"],
            unpredictable_pass=rows["unpredictable"]["service_pass"],
            recovery_pass=int(rows["temporary"]["recovery_days"] >= MIN_DAYS),
            count_pass=int(quiet >= TEST["min_quiet_days"]),
            time_pass=int(100 * slots <= TEST["max_reactive_pct"] * SLOTS * len(stable)),
        )
        response = sum(rows[k]["response_pass"] for k in PRIMARY)
        service = sum(rows[k]["service_pass"] for k in PRIMARY)
        yield dict(
            policy=policy,
            primary=int(policy == CANDIDATE),
            quiet_days=quiet,
            reactive_slots=slots,
            **controls,
            prior_controls_pass=int(all(controls.values())),
            response_cases=response,
            service_cases=service,
            overall_pass=int(all(controls.values()) and response == service == len(PRIMARY)),
        )


def run(dest):
    seen = TrialDays(check_inputs())
    train, tables = setup()
    verified = verify_controls(train, tables)
    dest.mkdir(exist_ok=True, parents=True)
    archive = dest / "decisions.jsonl.gz"
    baseline = {}
    reports = {k: [] for k in ("days", "tiers", "events", "alarms", "summary")}
    with (
        archive.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=4) as output,
    ):
        for name in CASES:
            days, tiers, events, alarms = evaluate(name, train, tables, seen, baseline, output)
            reports["days"].extend(days)
            reports["tiers"].extend(tiers)
            reports["events"].extend(events)
            reports["alarms"].extend(alarms)
            reports["summary"].extend(summarize(name, days, tiers, events))
            print(name, len(days), "plans", flush=True)
    reports["verdicts"] = list(verdicts(reports["days"], reports["summary"]))
    columns = next(r for r in reports["summary"] if "response_days" in r)
    reports["summary"] = [{k: r.get(k) for k in columns} for r in reports["summary"]]
    for name, rows in reports.items():
        write(dest / f"{name}.csv", rows)
    sources = [
        CONTRACT,
        SPEC,
        PRIOR / "provenance.json",
        Path("benchmarks/tier_errors.py"),
        Path(__file__).relative_to(Path.cwd()),
    ]
    meta = dict(
        phase="18E",
        simulation=True,
        paid_workers=0,
        inputs={str(p): sha(p) for p in sources},
        phase18_matched_intervals=verified,
        prior_days_excluded=len(seen.prior),
        unique_demand_days=len(seen.offers),
        unique_history_demand_pairs=len(seen.pairs),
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
