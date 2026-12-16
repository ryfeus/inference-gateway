"""Replay intact historical admission delays without reading target admission order."""

import csv
import json
from collections import defaultdict
from math import isclose, isfinite
from pathlib import Path
from statistics import median

from dispatch_report import p95
from fleet_calibration import Curves, need, rows, sha
from l4_profile import LIVE
from tail_cases import OFFSETS, REPEATS, key, registration_offset, schedule, trials
from tail_model import Probes, predict
from tail_report import measured

PRIOR = Path("results/2026-12-11-l4-decision-tail")
PROBES = Path("experiments/l4-decision-probes.csv")


def export_probes(derived, dest):
    """Optional rebuild from the verified Phase 22 private replay."""
    metadata = json.loads((LIVE / "provenance.json").read_bytes())
    manifests = {r["role"]: r["manifest_sha256"] for r in metadata["private_archives"]}
    prior = json.loads((PRIOR / "controls.json").read_bytes())
    records = []
    for rep, offset in enumerate(OFFSETS):
        control = json.loads((derived / f"tail-{rep}" / "controls.json").read_bytes())
        need(
            control["worker_manifest_sha256"] == manifests[f"check{rep}"]
            and control["lengths"] == prior["lengths"]
            and control["fixture"] == prior["fixture"],
            "Wrong decision controls",
        )
        for r in control["calibration"]:
            records.append(dict(offset_ms=offset, margin_ms=control["margin_ms"], **r))
    fields = (
        "offset_ms",
        "margin_ms",
        "experiment",
        "repeat",
        "size",
        "tokens",
        "width",
        "service_ms",
    )
    with dest.open("w", newline="") as f:
        writer = csv.DictWriter(f, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def probes(offset):
    data = rows(PROBES, offset_ms=offset)
    need(len(data) == 33, "Incomplete isolated probes")
    (margin,) = {float(r["margin_ms"]) for r in data}
    need(0 < margin < 500, "Invalid dispatch margin")
    for r in data:
        for field in ("repeat", "size", "tokens", "width"):
            if r[field]:
                r[field] = int(r[field])
        r["service_ms"] = float(r["service_ms"])
        need(isfinite(r["service_ms"]) and r["service_ms"] > 0, "Invalid probe time")
    return Probes(data), margin


def historical_lags():
    control = json.loads((PRIOR / "controls.json").read_bytes())
    path = PRIOR / "observations.csv"
    need(sha(path) == control["observations_sha256"], "Historical timing drift")
    lags = defaultdict(dict)
    for r in measured(rows(path)):
        group = lags[r["workload"], r["condition"], r["repeat"]]
        need(key(r) not in group, "Duplicate historical offer")
        # A refusal has no enqueue time. Use the recorded delay to attempted submission.
        admitted = r["enqueued_ms"]
        delay = r["lag_ms"] if admitted is None else admitted - r["at_ms"]
        need(isfinite(delay) and delay >= 0, "Invalid admission delay")
        group[key(r)] = delay
    need(set(lags) == set(trials()), "Incomplete delay scenarios")
    return control["lengths"], lags


def forecasts():
    """Compute every prediction before loading the evaluation outcomes."""
    lengths, lags = historical_lags()
    base = Curves()
    results = {}
    for offset in OFFSETS:
        fit, margin = probes(offset)
        with registration_offset(offset):
            for w, condition, rep in trials():
                if rep:
                    continue
                starts = {key(e): e["at"] for e in schedule(w, condition)}
                values = []
                for delays in [None, *(lags[w, condition, i] for i in range(REPEATS))]:
                    # Reuse the absolute-arrival replay with synthetic timestamps. This
                    # charges historical delays against the *new* scheduled deadlines.
                    arrivals = None
                    if delays is not None:
                        need(delays.keys() == starts.keys(), "Incomplete admission delays")
                        arrivals = {k: t + delays[k] for k, t in starts.items()}
                    sim = predict(
                        base,
                        fit,
                        w,
                        condition,
                        lengths[w],
                        margin,
                        "calibrated" if arrivals is None else "observed_order",
                        arrivals,
                    )
                    jobs = [j for j in sim.jobs.values() if j.offer.kind != "cold"]
                    need(len(jobs) == 96, "Lost decision offers")
                    values.append(
                        p95([j.finish - starts[j.offer.uid] for j in jobs if j.status == "ok"])
                    )
                results[offset, w, condition] = values
    return results


def compare():
    predicted = forecasts()
    scores = []
    seen = set()
    for r in rows(LIVE / "predictions.csv", step="calibrated"):
        case = int(r["offset_ms"]), r["workload"], r["condition"]
        identity = (*case, int(r["repeat"]))
        need(identity not in seen, "Duplicate evaluation ramp")
        seen.add(identity)
        scheduled, *samples = predicted[case]
        need(isclose(scheduled, float(r["simulated_p95_ms"]), abs_tol=1e-6), "Scheduled p95 drift")
        actual = float(r["measured_p95_ms"])
        scores.append(
            dict(
                offset_ms=case[0],
                workload=case[1],
                condition=case[2],
                repeat=identity[3],
                measured_ms=actual,
                scheduled_ms=scheduled,
                scheduled_ape=100 * abs(scheduled - actual) / actual,
                lag_min_ms=min(samples),
                lag_median_ms=median(samples),
                lag_max_ms=max(samples),
                lag_ape=100 * abs(median(samples) - actual) / actual,
            )
        )
    need(seen == {(off, *t) for off in OFFSETS for t in trials()}, "Incomplete evaluation")
    return scores
