"""Run the paired Phase 12 CPU simulation and export summaries and private event outcomes."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from math import ceil, inf
from pathlib import Path
from statistics import mean, median

from fleet_calibration import CFG, SOURCES, Curves, need, sha
from fleet_sim import MIB, Simulation
from fleet_workloads import scenario, validate
from report import percentile


def write(path, records):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=records[0], lineterminator="\n")
        writer.writeheader()
        for row in records:
            writer.writerow({k: round(v, 7) if isinstance(v, float) else v for k, v in row.items()})


def checks(records):
    groups = defaultdict(list)
    for r in records:
        groups[r["track"], r["metric"]].append(r)
    result = []
    for (track, metric), group in groups.items():
        errs = [r["error"] for r in group]
        unit = group[0]["error_unit"]
        limit = group[0]["limit"]
        score = mean(errs) if unit == "pp" else median(errs)
        result.append(
            dict(
                simulation_check=1,
                track=track,
                metric=metric,
                n=len(errs),
                unit=unit,
                mean=mean(errs),
                median=median(errs),
                p95=percentile(errs, 0.95),
                maximum=max(errs),
                target=limit,
                passed=int(score <= limit),
            )
        )
    return result


def metrics(jobs, seconds):
    status = Counter(j.status for j in jobs)
    ok = [j for j in jobs if j.status == "ok"]
    latencies = [j.finish - j.offer.at for j in ok]
    won = sum(j.won for j in jobs)
    times = [j.start - j.offer.at for j in jobs if j.start is not None]
    first = [j.first - j.offer.at for j in jobs if j.first is not None]
    gen = jobs[0].offer.model == "gen"
    return dict(
        offered=len(jobs),
        completed=len(ok),
        rejected=status["rejected"],
        capacity=status["capacity"],
        expired=status["expired"],
        timeout=status["timeout"],
        withdrawn=status["withdrawn"],
        coverage=len(ok) / len(jobs),
        accuracy=None if gen or not ok else sum(j.offer.correct for j in ok) / len(ok),
        wins=won,
        attainment=won / len(jobs),
        goodput_s=won / seconds,
        useful_tokens_s=sum(j.offer.output for j in ok if j.won) / seconds if gen else None,
        queue_p95_ms=percentile(times, 0.95),
        first_p95_ms=percentile(first, 0.95),
        p50_ms=percentile(latencies, 0.5),
        p95_ms=percentile(latencies, 0.95),
    )


def summary(sim, model):
    jobs = [j for j in sim.jobs.values() if j.offer.model == model and j.offer.kind != "cold"]
    cold = [j for j in sim.jobs.values() if j.offer.model == model and j.offer.kind == "cold"]
    seconds = sim.last / 1000
    classes = {
        kind: metrics([j for j in jobs if j.offer.kind == kind], seconds)
        for kind in sorted({j.offer.kind for j in jobs})
    }
    attained = [m["attainment"] for m in classes.values()]
    fairness = (
        sum(attained) ** 2 / (len(classes) * sum(a * a for a in attained))
        if any(attained)
        else None
    )
    m = metrics(jobs, seconds)
    cost = len(sim.workers) * seconds * CFG["usd_per_worker_hour"] / 3600
    tiers = Counter(j.hit for j in jobs)
    return dict(
        **m,
        seconds=seconds,
        jain=fairness,
        worst_class=min(attained),
        gpu_hits=tiers["gpu"],
        cpu_hits=tiers["cpu"],
        misses=tiers["miss"],
        cold_offered=len(cold),
        cold_done=sum(j.status == "ok" for j in cold),
        workers=len(sim.workers),
        fleet_usd=cost,
        usd_per_win=cost / m["wins"] if m["wins"] else None,
    ), classes


def outcomes(sim):
    for j in sim.jobs.values():
        yield dict(
            uid=j.offer.uid,
            worker=j.worker,
            hit=j.hit,
            start=j.start,
            first=j.first,
            finish=j.finish,
            status=j.status,
            batch=j.batch,
            transfer_ms=j.transfer,
            won=j.won,
        )


def worker_rows(sim):
    for w in sim.workers:
        yield dict(
            worker=w.index,
            final_model=w.model,
            gpu_peak_mib=w.gpu.peak / MIB,
            host_peak_mib=w.cpu.peak / MIB,
            evictions=w.gpu.evictions,
            host_evictions=w.cpu.evictions,
            utilization=w.stats["busy_ms"] / sim.last,
            **{
                key: w.stats[key]
                for key in (
                    "peak_queue",
                    "encodes",
                    "batches",
                    "encode_ms",
                    "question_ms",
                    "prefill_ms",
                    "restore_ms",
                    "offload_ms",
                    "busy_ms",
                    "switches",
                )
            },
        )


def treatments(fit):
    workers = CFG["workers"]
    for rep in range(3):
        for model in ("gen", "dec"):
            for label, variation in CFG["scenarios"].items():
                offers, end = scenario(fit, model, rep, **variation)
                models = [model] * variation.get("workers", workers)
                for policy in CFG["policies"]:
                    yield (
                        "routing",
                        label,
                        policy,
                        rep,
                        models,
                        offers,
                        end,
                        dict(policy=policy, **variation),
                    )
                if len(models) == workers:
                    for split in range(1, workers):
                        yield (
                            "stages",
                            label,
                            f"split_{split}",
                            rep,
                            models,
                            offers,
                            end,
                            dict(split=split, **variation),
                        )
                if label == "base":
                    for k in range(1, workers):
                        yield (
                            "allocation",
                            label,
                            f"urgent_{k}",
                            rep,
                            models,
                            offers,
                            end,
                            dict(urgent_workers=k),
                        )
        # Cover a longer generation trace with decision ramps at fixed intervals.
        gen, gen_end = scenario(fit, "gen", rep)
        dec, dec_end = scenario(fit, "dec", rep)
        gap = CFG["mix_gap_ms"]
        copies = ceil(gen_end / gap)
        combined = gen + [
            replace(
                o,
                uid=f"{i}/{o.uid}",
                at=o.at + i * gap,
                key=f"{i}/{o.key}" if o.kind == "cold" else o.key,
            )
            for i in range(copies)
            for o in dec
        ]
        combined.sort(key=lambda r: r.at)
        horizon = max(gen_end, (copies - 1) * gap + dec_end)
        for k in range(1, workers):
            yield (
                "placement",
                "mixed",
                f"pinned_{k}",
                rep,
                ["gen"] * k + ["dec"] * (workers - k),
                combined,
                horizon,
                dict(pinned=True),
            )
        for cost in CFG["switch_costs_ms"]:
            yield (
                "placement",
                "mixed",
                f"swap_{cost}",
                rep,
                ["gen", "gen", "dec", "dec"],
                combined,
                horizon,
                dict(switch_ms=cost),
            )


def aggregate(runs):
    groups = defaultdict(list)
    keys = ("track", "experiment", "scenario", "policy")
    for r in runs:
        groups[tuple(r[k] for k in keys)].append(r)
    result = []
    for key, group in groups.items():
        need(sorted(r["repeat"] for r in group) == [0, 1, 2], "Incomplete comparison")
        row = dict(zip(keys, key, strict=True))
        row["simulated"] = 1
        row.update(offered=sum(r["offered"] for r in group), wins=sum(r["wins"] for r in group))
        row["pooled_attainment"] = row["wins"] / row["offered"]
        for col in (
            "attainment",
            "goodput_s",
            "jain",
            "worst_class",
            "p95_ms",
            "useful_tokens_s",
            "usd_per_win",
            "gpu_hits",
            "cpu_hits",
            "network_mib",
            "replicas",
            "switches",
            "evictions",
            "rejected",
            "withdrawn",
            "cold_done",
            "seconds",
        ):
            values = [r[col] for r in group]
            row[col] = median(values) if None not in values else None
            if col in ("attainment", "goodput_s"):
                row[col + "_min"], row[col + "_max"] = min(values), max(values)
        result.append(row)
    return result


def run(dest, archive):
    fit = Curves()
    dest.mkdir(parents=True, exist_ok=True)
    archive.parent.mkdir(parents=True, exist_ok=True)
    validation = validate(fit)
    write(dest / "holdouts.csv", validation)
    write(dest / "validation.csv", checks(validation))
    runs, classes, workers = [], [], []
    inputs = {}
    with (
        archive.open("wb") as raw_file,
        gzip.GzipFile(fileobj=raw_file, filename="", mode="wb", mtime=0) as f,
    ):
        for i, (exp, label, policy, rep, models, offers, end, settings) in enumerate(
            treatments(fit)
        ):
            trace = [{k: (None if v == inf else v) for k, v in asdict(o).items()} for o in offers]
            raw = json.dumps(trace, sort_keys=True, allow_nan=False).encode()
            digest = hashlib.sha256(raw).hexdigest()
            key = (tuple(sorted(set(models))), label, rep)
            need(inputs.setdefault(key, digest) == digest, "Unpaired arrivals")
            sim = Simulation(fit, models, **settings).run(offers, end)
            meta = dict(
                simulated=1, run=i, experiment=exp, scenario=label, policy=policy, repeat=rep
            )
            stats = list(worker_rows(sim))
            workers.extend([{**meta, **r} for r in stats])
            f.write(
                (
                    json.dumps(
                        dict(
                            **meta,
                            trace=digest,
                            offers=trace,
                            settings=settings,
                            models=models,
                            horizon=end,
                            jobs=list(outcomes(sim)),
                        ),
                        allow_nan=False,
                    )
                    + "\n"
                ).encode()
            )
            for model in sorted(set(models)):
                header = dict(**meta, track=model, trace_sha256=digest)
                summary_row, by_kind = summary(sim, model)
                need(summary_row["capacity"] == 0, "Offer cannot fit worker")
                runs.append(
                    dict(
                        **header,
                        **summary_row,
                        network_mib=sim.bytes / MIB,
                        replicas=sim.replicas,
                        switches=sum(w["switches"] for w in stats),
                        evictions=sum(w["evictions"] for w in stats),
                    )
                )
                for kind, row in by_kind.items():
                    classes.append(dict(**header, kind=kind, **row))
            if i % 100 == 0:
                print("simulated", i, flush=True)
    for filename, table in (
        ("runs", runs),
        ("classes", classes),
        ("workers", workers),
        ("policies", aggregate(runs)),
    ):
        write(dest / (filename + ".csv"), table)
    inputs = {str(p): sha(p) for p in SOURCES}
    for name in (
        "fleet_calibration",
        "fleet_sim",
        "fleet_workloads",
        "fleet_report",
        "dispatch_cases",
        "trace_cases",
        "overload",
        "scheduling",
        "report",
    ):
        p = Path("benchmarks") / (name + ".py")
        inputs[str(p)] = sha(p)
    provenance = dict(
        simulated=True,
        physical_workers_launched=0,
        fit=fit.describe(),
        inputs_sha256=inputs,
        config=CFG,
        raw_outcomes_sha256=sha(archive),
        simulations=i + 1,
        track_runs=len(runs),
        offers=sum(r["offered"] + r["cold_offered"] for r in runs),
    )
    (dest / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    print("simulated", i + 1, "track runs", len(runs), "offers", provenance["offers"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    run(args.dest, args.archive)
