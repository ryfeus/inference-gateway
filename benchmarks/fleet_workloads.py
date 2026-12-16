"""Use offers and full-pass labels as inputs. Holdout performance enters scoring only."""

import json
from dataclasses import replace
from functools import lru_cache
from math import inf
from pathlib import Path

import dispatch_cases
import overload
from fleet_calibration import AGENT, CFG, DEC, LOAD, need, rows
from fleet_sim import Offer, Simulation
from report import percentile

SHAPES = json.loads(Path("experiments/scheduling.json").read_bytes())["classes"]
DEC_END = sum(d for d, _ in dispatch_cases.PHASES.values())
GEN_END = 1000 * max(end for _, _, end in overload.stages())


@lru_cache
def generation(rep):
    group = rows(LOAD / "requests.csv", policy="unbounded", repeat=rep)
    result = []
    for job, r in zip(overload.workload(rep), group, strict=True):
        kind = job["kind"]
        need(
            (job["sha256"], job["arrival"], kind, job["seq"])
            == (r["sha256"], float(r["arrival"]), r["kind"], int(r["seq"])),
            "Phase 5 drift",
        )
        deadlines = overload.CFG["classes"][kind]
        result.append(
            Offer(
                str(job["seq"]),
                job["arrival"] * 1000,
                "gen",
                kind,
                kind,
                job["input"],
                deadlines["completion_s"] * 1000,
                deadlines["ttft_s"] * 1000,
                job["expected_cached"],
                job["output"],
            )
        )
    need(len(result) == 36, "Incomplete ramp")
    return tuple(result)


@lru_cache
def decisions(fit, workload):
    data = rows(
        AGENT / "decisions.csv",
        engine="decider",
        mode="fresh",
        profile="serial",
        temperature="cold",
        repeat=0,
        workload=workload,
    )
    refs = {r["trace"] + "-" + r["family"]: r for r in data}
    need(len(data) == len(refs) == 24, "Missing or duplicate references")
    result = []
    for i, e in enumerate(dispatch_cases.offers(workload)):
        uid = f"{workload}-{i}"
        if e["kind"] == "cold":
            result.append(Offer(uid, e["at"], "dec", "cold", uid, e["length"] + 13))
            continue
        ref = refs[e["name"]]
        need(
            e["digest"] == ref["payload_sha"]
            and (ref["status"] == "ok" or ref["status"] == "cancelled" and e["withdraw"] == 15),
            "Decision input drift",
        )
        size = "short" if len(e["state"]) < 2000 else "long"
        tokens = fit.state_proxy[size] + (
            fit.state_proxy["extra"] if workload == "verification" else 0
        )
        result.append(
            Offer(
                uid,
                e["at"],
                "dec",
                e["kind"],
                ref["state_sha"],
                tokens,
                e["deadline"],
                correct=ref["correct"] == "1",
                withdraw=e["withdraw"] or inf,
            )
        )
    need(len(result) == 103, "Incomplete decision ramp")
    return tuple(result)


def validate(fit):
    records = []

    def score(track, case, rep, metric, measured, prediction):
        delta = prediction - measured
        unit = "pp" if metric == "attainment_pct" else "pct"
        error = abs(delta) if unit == "pp" else 100 * abs(delta) / measured
        limit = CFG["limits"]["mean_attainment_pp" if unit == "pp" else "median_ape_pct"]
        records.append(
            dict(
                track=track,
                case=case,
                repeat=rep,
                metric=metric,
                measured=measured,
                simulated=prediction,
                error=error,
                error_unit=unit,
                limit=limit,
            )
        )

    for rep in range(3):
        items = generation(rep)
        sim = Simulation(fit, ["gen"], host_multiple=0).run(
            items, GEN_END, dict.fromkeys(r.obj for r in items if r.shared)
        )
        (actual,) = rows(LOAD / "repeats.csv", policy="unbounded", repeat=rep)
        actual_jobs = rows(LOAD / "requests.csv", policy="unbounded", repeat=rep)
        wins = sum(j.won for j in sim.jobs.values())

        def check(metric, obs, pred, rep=rep):
            score("gen", "unbounded", rep, metric, obs, pred)

        check("goodput_s", float(actual["request_goodput"]), 1000 * wins / sim.last)
        check(
            "attainment_pct", 100 * int(actual["successful"]) / len(items), 100 * wins / len(items)
        )
        check(
            "p95_ms",
            percentile(
                [1000 * (float(r["finish"]) - float(r["arrival"])) for r in actual_jobs], 0.95
            ),
            percentile([j.finish - j.offer.at for j in sim.jobs.values()], 0.95),
        )
    for workload in dispatch_cases.WORKLOADS:
        items = decisions(fit, workload)
        for rep in range(2):
            data = rows(DEC / "offers.csv", policy="fifo", workload=workload, repeat=rep)
            for e, r in zip(dispatch_cases.offers(workload), data, strict=True):
                need(
                    (e["at"], e["kind"], e["name"]) == (int(r["at_ms"]), r["kind"], r["name"]),
                    "Phase 8.6 drift",
                )
            sim = Simulation(fit, ["dec"], frozen_mib=512, host_multiple=0).run(
                items, DEC_END, dict.fromkeys(r.obj for r in items if r.kind != "cold")
            )
            (actual,) = rows(DEC / "runs.csv", policy="fifo", workload=workload, repeat=rep)
            js = [j for j in sim.jobs.values() if j.offer.kind != "cold"]
            wins = sum(j.won for j in js)
            need(len(js) == int(actual["offered"]) == 96, "Unmatched decision count")
            score(
                "dec", workload, rep, "goodput_s", float(actual["goodput"]), 1000 * wins / sim.last
            )
            score(
                "dec",
                workload,
                rep,
                "attainment_pct",
                100 * float(actual["attainment"]),
                100 * wins / 96,
            )
            complete = sorted(j.finish - j.offer.at for j in js if j.status == "ok")
            score(
                "dec",
                workload,
                rep,
                "p95_ms",
                float(actual["p95_ms"]),
                complete[(95 * len(complete) - 1) // 100],
            )
    for r in rows(DEC / "blocking.csv"):
        cold = Offer("block", 0, "dec", "cold", "fresh", int(r["tokens"]))
        urgent = Offer("wait", 0.1, "dec", "urgent", "ready", 1037)
        sim = Simulation(fit, ["dec"], frozen_mib=512, collect_ms=0).run(
            [cold, urgent], seed=[urgent.obj]
        )
        score(
            "blocking", r["size"], int(r["repeat"]), "elapsed_ms", float(r["elapsed_ms"]), sim.last
        )
    need(len(records) == 29, "Missing validation trace")
    return records


def scenario(fit, model, rep, **opts):
    """Three paired orderings. Preserve deadlines while compressing the release clock."""
    spacing = opts.get("spacing", 1)
    if model == "gen":
        factor = spacing / CFG["generation_speedup"]
        items = []
        for r in generation(rep):
            shared = SHAPES[r.kind]["prefix"] if opts.get("hot") else r.shared
            items.append(replace(r, at=r.at * factor, shared=0 if opts.get("unique") else shared))
        return items, GEN_END * factor
    items = []
    for i in range(CFG["decision_groups"]):
        workload = dispatch_cases.WORKLOADS[CFG["group_orders"][rep][i]]
        for r in decisions(fit, workload):
            uid = f"{i}/{r.uid}"
            key = f"{i}/{r.key}"
            if opts.get("hot") and r.kind != "cold":
                key = r.key
            if opts.get("unique"):
                key = uid
            offset = i * CFG["group_gap_ms"]
            items.append(replace(r, uid=uid, key=key, at=(r.at + offset) * spacing))
    return sorted(items, key=lambda r: r.at), (
        DEC_END + (CFG["decision_groups"] - 1) * CFG["group_gap_ms"]
    ) * spacing
