"""Reduce the three matched experiments against manifest-pinned vLLM controls."""

import argparse
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import median

import prefill_contention as burst
import scheduling as schedule
from prefill_report import summarize_repeat, times, token_gaps
from prefix_cache_report import total
from pressure_cases import CFG, CODES, digest, trace
from report import percentile
from sglang_trial import ARMS, require

REFERENCES = {
    "retry": "f97647b6e997e4e43ddc1b64e1b6b0779ba407aa3700dd9a15200fc87e4d027a",
    "pressure": "485d0b0e1f1bfd1ca9c3c3d845012f1f52729592251ab083babc24345b26658e",
    "prefill": "4a3131cd71d9345e255bfcb1509f34c6620e2aae0ec9b561d7b239e559ec5343",
    "scheduling": "6b6a8938a3ee2e03f9ddc5d1dc4b92b7a2af8d03d7b5429d67aa365362763b13",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root, expected=None):
    manifest = root / "SHA256SUMS"
    if expected:
        require(sha(manifest) == expected, "Wrong reference archive")
    files = set()
    for line in manifest.read_text().splitlines():
        checksum, name = line.split("  ", 1)
        path = (root / name).resolve()
        require(
            path.is_relative_to(root.resolve()) and path not in files, "Duplicate or unsafe member"
        )
        require(sha(path) == checksum, "Archive checksum mismatch")
        files.add(path)
    require(
        files
        and all(p.resolve() in files for p in root.rglob("*") if p.is_file() and p != manifest),
        "Unverified evidence",
    )


def read(path):
    return json.loads(path.read_bytes())


def groups(root, mode):
    result = {}
    for line in (root / f"{mode}.jsonl").read_text().splitlines():
        row = json.loads(line)
        key = row["kind"], row["key"]
        require(key not in result, "Duplicate trial")
        result[key] = row
    return result


def output(row, length, count):
    usage = row.get("meta", row.get("usage"))
    require(
        usage["prompt_tokens"] == length and usage["completion_tokens"] == count, "Unmatched counts"
    )
    events = row["events"]
    times = [e["ms"] for e in events if e["ids"]]
    ids = [i for e in events for i in e["ids"]]
    require(
        len(ids) == count
        and times == sorted(times)
        and 0 < times[0] <= times[-1] <= row["latency_ms"]
        and row["ttft_ms"] == times[0]
        and math.isfinite(row["latency_ms"]),
        "Invalid delivery stream",
    )
    if "meta" in row:
        require(usage["finish_reason"]["type"] == "length", "Incomplete generation")
    else:
        require(row["ok"], "Failed reference")
    return ids


def first_difference(ids, control):
    return next((i for i, (x, y) in enumerate(zip(ids, control, strict=True), 1) if x != y), None)


def hits(row):
    if "meta" not in row:
        return row["usage"]["prompt_tokens_details"]["cached_tokens"], 0
    meta = row["meta"]
    details = meta.get("cached_tokens_details") or {}
    device, host = details.get("device", 0), details.get("host", 0)
    require(
        min(device, host) >= 0
        and not details.get("storage")
        and device + host == meta["cached_tokens"],
        "Unattributed cached tokens",
    )
    return device, host


def count_delta(root, live, before="before", after="after"):
    def value(name):
        if live:
            with gzip.open(root / f"{name}.prom.gz", "rt") as f:
                return total(f.read(), "sglang:num_retracted_requests_total")
        return total((root / f"{name}.prom").read_text(), "vllm:num_preemptions_total")

    a, b = value(before), value(after)
    if a is None or b is None:
        return None
    require(b >= a, "Counter reset")
    return int(b - a)


def pressure_counters(root, phase, n, sums):
    """SGLang creates source-specific series on first use."""

    def scrape(key):
        with gzip.open(root / f"{key}.prom.gz", "rt") as f:
            return f.read()

    before = scrape("before" if not phase else f"pressure-{phase - 1}-2")
    after = scrape(f"pressure-{phase}-2")

    def delta(name, **labels):
        metric = "sglang:" + name + "_total"
        start = total(before, metric, **labels) or 0
        finish = total(after, metric, **labels) or 0
        require(finish >= start, f"Counter reset for {name}")
        return int(finish - start)

    require(
        delta("prompt_tokens") == n * 1056 and delta("generation_tokens") == n,
        "Inconsistent server token totals",
    )
    for source in ("device", "host"):
        require(
            delta("cached_tokens", cache_source=source) == sums[source],
            "Inconsistent " + source + " hits",
        )
    return delta("evicted_tokens")


def pressure(controls, paths):
    tables = []
    pairs = []
    full = groups(controls, "off")
    cached = groups(controls, "bf16")
    for mode in ("off", "bf16", "radix", "hicache"):
        seen = set()
        for phase, size in enumerate(CFG["working_sets"]):
            selected = []
            elapsed = 0
            for sweep in range(CFG["sweeps"]):
                key = f"{phase}-{sweep}"
                ref = full["pressure", key]
                if mode in paths:
                    sample = read(paths[mode] / f"pressure-{key}.json")
                    require((phase, sweep) == (sample["phase"], sample["sweep"]), "Incorrect sweep")
                else:
                    sample = ref if mode == "off" else cached["pressure", key]
                seconds = sample["seconds"]
                require(math.isfinite(seconds) and seconds > 0, "Invalid pressure window")
                elapsed += seconds
                expected = [(c, k) for p, s, c, k in trace() if p == phase and s == sweep]
                for i, (r, a, (cat, item)) in enumerate(
                    zip(sample["rows"], ref["rows"], expected, strict=True)
                ):
                    label = CODES[(item * 7 + 1) % 4]
                    require(
                        r["sha"] == a["sha"]
                        and (r["category"], r["item"], r["label"]) == (cat, item, label),
                        "Pressure input drift",
                    )
                    ids = output(r, 1056, 1)
                    gpu, host = hits(r)
                    require(
                        gpu + host <= 1024 and (not host or mode == "hicache"), "Unexpected tier"
                    )
                    require(item in seen or gpu + host == 0, "First-use hit")
                    correct = r["text"].strip() == label
                    row = dict(
                        mode=mode,
                        phase=phase,
                        sweep=sweep,
                        index=i,
                        category=cat,
                        item=item,
                        first=int(item not in seen),
                        device=gpu,
                        host=host,
                        ttft_ms=r["ttft_ms"],
                        correct=int(correct),
                        on_time=int(correct and r["ttft_ms"] <= CFG["deadline_ms"]),
                        changed=int(ids != output(a, 1056, 1)),
                    )
                    seen.add(item)
                    pairs.append(row)
                    selected.append(row)
            n = len(selected)
            sums = {
                k: sum(r[k] for r in selected)
                for k in ("device", "host", "first", "correct", "on_time", "changed")
            }
            misses = sum(not (r["device"] or r["host"] or r["first"]) for r in selected)
            tables.append(
                dict(
                    mode=mode,
                    phase=phase,
                    prefixes=size,
                    offers=n,
                    **sums,
                    partial=sum(0 < r["device"] + r["host"] < 1024 for r in selected),
                    sg_evicted_tokens=pressure_counters(paths[mode], phase, n, sums)
                    if mode in paths
                    else None,
                    repeat_misses=misses,
                    seconds=elapsed,
                    goodput=sums["on_time"] / elapsed,
                    reuse_pct=100 * (sums["device"] + sums["host"]) / (1024 * n),
                    p95_ms=percentile([r["ttft_ms"] for r in selected], 0.95),
                )
            )
    return tables, pairs


def restores(controls, retry, paths):
    records = []
    base = groups(retry, "old-off")
    for mode in ("old-off", "old-native", "lmcache", "radix", "hicache"):
        arms = None
        if mode not in paths:
            arms = base if mode == "old-off" else groups(controls, mode)
        for rep in range(3):
            key = f"4096-{rep}"
            if arms is None:
                probes = read(paths[mode] / f"restore-{rep}.json")
                require(
                    [r["stage"] for r in probes]
                    == ["construct", "resident"] + ["displace"] * 5 + ["restore"],
                    "Invalid eviction sequence",
                )
                for r in probes[2:-1]:
                    output(r, 4128, 1)
                    require(sum(hits(r)) == 0, "Displacement prefix already resident")
            for idx, stage in enumerate(("construct", "resident", "restore")):
                ref = base[stage, key]["rows"][0]
                if arms is None:
                    r = probes[(0, 1, -1)[idx]]
                    device, host = hits(r)
                else:
                    g = arms[stage, key]
                    (r,) = g["rows"]
                    device = int(g["stats"]["local_hit_tokens"])
                    host = int(g["stats"]["external_hit_tokens"])
                require(
                    r["sha"] == ref["sha"] and r["label"] == ref["label"], "Unmatched connector"
                )
                records.append(
                    dict(
                        mode=mode,
                        repeat=rep,
                        stage=stage,
                        device=device,
                        host=host,
                        ttft_ms=r["ttft_ms"],
                        correct=int(r["text"].strip() == ref["label"]),
                        changed=int(output(r, 4128, 1) != output(ref, 4128, 1)),
                    )
                )
    return records


def prefill(controls, paths):
    engine = burst.CFG["engines"][0]
    base = controls / "chunked-b2048-s8"
    results = []
    pairs = []
    for rep in range(3):
        prior = summarize_repeat(base, engine, 4, rep)
        for arm in ("vllm", "separate", "mixed"):
            case_rows = {}
            release = {}
            for case in ("solo", "quiet", "mixed"):
                name = f"c{0 if case == 'solo' else 4}-r{rep}-{case}"
                root = (base if arm == "vllm" else paths[arm]) / name
                group = read(root / "group.json")
                actual = read(root / "streams.json")
                reference = read(base / name / "streams.json")
                require((group["condition"], group["repeat"]) == (case, rep), "Misplaced burst")
                release[case] = group["release_s"]
                case_rows[case] = actual
                act, arr = burst.payloads(0 if case == "solo" else 4, rep)
                for role, payloads in (
                    ("incumbents", act),
                    ("arrivals", [] if case == "quiet" else arr),
                ):
                    for i, (r, a, p) in enumerate(
                        zip(actual[role], reference[role], payloads, strict=True)
                    ):
                        expected = digest(p.get("messages", p.get("prompt")))
                        require(
                            r["input_sha256"] == a["input_sha256"] == expected,
                            "Phase 3 input changed",
                        )
                        length = 112 if role == "incumbents" else 8208
                        if arm != "vllm":
                            require(sum(hits(r)) == 0, "Unexpected cache hit")
                            if role == "arrivals":
                                require(r["sha"] == expected, "Mismatched burst IDs")
                        ids = output(r, length, p["max_tokens"])
                        control = output(a, length, p["max_tokens"])
                        pairs.append(
                            dict(
                                mode=arm,
                                repeat=rep,
                                condition=case,
                                role=role,
                                index=i,
                                input_sha256=expected,
                                changed=int(ids != control),
                                first_difference=first_difference(ids, control),
                                ttft_ms=r["ttft_ms"],
                            )
                        )
                        if role == "incumbents":
                            count = sum(k for t, k in times(r) if t <= release[case])
                            require(
                                24 <= count < 256
                                and count == group["incumbent_tokens_at_release"][i],
                                "Wrong barrier",
                            )
                        else:
                            require(r["start_s"] >= release[case], "Early arrival")
            inc = case_rows["mixed"]["incumbents"]
            incoming = case_rows["mixed"]["arrivals"]
            last = max(times(r)[0][0] for r in incoming)
            duration = last - release["mixed"]
            stats = {}
            for case in ("quiet", "mixed"):
                start = release[case]
                gaps = token_gaps(case_rows[case]["incumbents"], start, start + duration)
                stats.update({f"{case}_{k}": v for k, v in gaps.items() if k != "p50_ms"})
            starts = [r["start_s"] for r in incoming]
            summary = dict(
                mode=arm,
                repeat=rep,
                burst_ttft_p95_ms=percentile([r["ttft_ms"] for r in incoming], 0.95),
                solo_ttft_p95_ms=percentile(
                    [r["ttft_ms"] for r in case_rows["solo"]["arrivals"]], 0.95
                ),
                dispatch_spread_ms=(max(starts) - min(starts)) * 1000,
                live_at_last=sum(times(r)[-1][0] > last for r in inc),
                window_ms=duration * 1000,
                retractions_or_preemptions=prior["preemptions"]
                if arm == "vllm"
                else sum(r["meta"]["num_retractions"] for r in inc + incoming),
                **stats,
            )
            if arm == "vllm":
                for k in ("burst_ttft_p95_ms", "solo_ttft_p95_ms", "mixed_p95_ms", "quiet_p95_ms"):
                    require(math.isclose(summary[k], prior[k]), "Phase 3 statistic drift")
            results.append(summary)
    return results, pairs


def scheduling(controls, paths):
    offers = []
    repeats = []
    for policy, arm in (("native-prefix", "lpm"), ("native-priority", "priority")):
        for rep in range(schedule.CFG["repeats"]):
            base = controls / f"{policy}-r{rep}"
            ref = read(base / "trace.json")
            jobs = schedule.requests(rep)
            for mode in (policy, arm):
                live = mode == arm
                path = paths[mode] / f"r{rep}" if live else base
                run = read(path / "trace.json")
                if live:
                    primes = read(path / "primes.json")
                    for kind, prime in zip(schedule.CLASSES, primes, strict=True):
                        prompt = schedule.prefix(kind, rep) + [21111] * 16
                        require(
                            prime["sha"] == digest(prompt) and sum(hits(prime)) == 0,
                            "Prime mismatch",
                        )
                        output(prime, len(prompt), 1)
                batch = []
                for job, meta, reference in zip(
                    jobs, run["requests"], ref["requests"], strict=True
                ):
                    seq = job["seq"]
                    name = f"stream-{seq:02d}.json"
                    r = read(path / name)
                    a = read(base / name)
                    require(
                        job["sha256"] == reference["sha256"]
                        and job["kind"] == reference["kind"]
                        and job["deadline"] == reference["deadline"],
                        "Changed reference",
                    )
                    require(
                        seq == meta["seq"] == reference["seq"]
                        and job["arrival"] == meta["arrival"] == reference["arrival"],
                        "Changed schedule",
                    )
                    if live:
                        priority = (
                            schedule.CLASSES[job["kind"]]["priority"] if arm == "priority" else None
                        )
                        require(
                            job["sha256"] == r["sha"] and r["priority"] == priority,
                            "Input or priority drift",
                        )
                    ids = output(r, job["input"], job["output"])
                    ref_ids = output(a, job["input"], job["output"])
                    start = r["start_s"] - run["epoch"] if live else meta["stream_start_s"]
                    first = start + r["ttft_ms"] / 1000
                    finish = meta["finish_s"]
                    require(
                        job["arrival"] - 1e-5 <= start <= first <= finish and math.isfinite(finish),
                        "Invalid service timing",
                    )
                    if not live:
                        require(math.isclose(first, meta["first_s"], abs_tol=1e-6), "TTFT drift")
                    gpu, host = hits(r)
                    require(not host, "Unexpected host hit")
                    delay = first - job["arrival"]
                    batch.append(
                        dict(
                            mode=mode,
                            repeat=rep,
                            seq=seq,
                            kind=job["kind"],
                            input_sha256=job["sha256"],
                            seeded=int(job["expected_cached"] > 0),
                            potential=job["expected_cached"],
                            cached=gpu,
                            input=job["input"],
                            output=job["output"],
                            arrival_s=job["arrival"],
                            lateness_ms=(start - job["arrival"]) * 1000,
                            ttft_s=delay,
                            finish_s=finish,
                            deadline_miss=int(first > job["deadline"]),
                            starved=int(delay > schedule.CFG["starvation_s"]),
                            changed=int(ids != ref_ids),
                            first_difference=first_difference(ids, ref_ids),
                            retractions=r["meta"]["num_retractions"] if live else None,
                        )
                    )
                offers.extend(batch)
                elapsed = max(r["finish_s"] for r in batch)
                repeats.append(
                    dict(
                        mode=mode,
                        repeat=rep,
                        seconds=elapsed,
                        tokens_s=sum(r["output"] for r in batch) / elapsed,
                        late_ms=max(r["lateness_ms"] for r in batch),
                        retractions_or_preemptions=sum(r["retractions"] for r in batch)
                        if live
                        else ref["preemptions"],
                        counter_delta=count_delta(path, live),
                        **{
                            k: sum(r[k] for r in batch)
                            for k in ("potential", "cached", "deadline_miss", "starved", "changed")
                        },
                    )
                )
    return offers, repeats


def repeat_p95(rows):
    """Phase 4 reports the median of three within-repeat p95 values."""
    values = []
    for rep in range(schedule.CFG["repeats"]):
        times = [r["ttft_s"] for r in rows if r["repeat"] == rep]
        require(times and len(times) * schedule.CFG["repeats"] == len(rows), "Incomplete repeats")
        values.append(percentile(times, 0.95))
    return median(values)


def classes(offers):
    summary = []
    for mode in dict.fromkeys(r["mode"] for r in offers):
        for kind in [*schedule.CLASSES, "all"]:
            rows = [r for r in offers if r["mode"] == mode and (kind == "all" or kind == r["kind"])]
            summary.append(
                dict(
                    mode=mode,
                    kind=kind,
                    offers=len(rows),
                    p95_s=repeat_p95(rows),
                    pooled_p95_s=percentile([r["ttft_s"] for r in rows], 0.95),
                    hot_p50_s=median(r["ttft_s"] for r in rows if r["seeded"]),
                    cold_p50_s=median(r["ttft_s"] for r in rows if not r["seeded"]),
                    **{
                        k: sum(r[k] for r in rows)
                        for k in ("cached", "deadline_miss", "starved", "changed")
                    },
                )
            )
    return summary


def check_settings(arm, config):
    pressure_mode = arm in ("radix", "hicache")
    scheduling_mode = arm in ("lpm", "priority")
    expected = dict(
        version="1.0.0",
        dtype="bfloat16",
        kv_cache_dtype="auto",
        page_size=64,
        context_length=18432 if scheduling_mode else 8448,
        max_running_requests=16 if pressure_mode else 8,
        max_total_num_tokens=18432 if pressure_mode else 76800,
        chunked_prefill_size=2048,
        max_prefill_tokens=2048,
        disable_prefill_cuda_graph=True,
        disable_decode_cuda_graph=True,
        attention_backend="triton",
        schedule_policy="lpm" if arm == "lpm" else "fcfs",
        enable_priority_scheduling=arm == "priority",
        enable_hierarchical_cache=arm == "hicache",
        disable_radix_cache=arm in ("separate", "mixed"),
        enable_mixed_chunk=arm in ("mixed", "lpm", "priority"),
        incremental_streaming_output=True,
        stream_interval=1,
    )
    if arm == "priority":
        expected.update(
            schedule_low_priority_values_first=True,
            priority_scheduling_preemption_threshold=0,
            disable_priority_preemption=False,
        )
    if arm == "hicache":
        expected.update(hicache_size=8, hicache_write_policy="write_through")
    for key, value in expected.items():
        require(config.get(key) == value, f"Unexpected {arm} {key}={config.get(key)}")


def sources(main, retries, controls):
    verify(main)
    if not retries:
        require((main / "exit-code.txt").read_text().strip() == "0", "Failed trial")
    origins = dict.fromkeys(ARMS, main)
    first_log = (main / "host.log").read_text().splitlines()
    for mode, root in retries:
        require(mode in ARMS and origins[mode] == main, "Duplicate or unknown replacement")
        require(
            f"Failed {mode}" in first_log and f"Completed {mode}" not in first_log,
            "Cannot replace successful run",
        )
        verify(root)
        require((root / "exit-code.txt").read_text().strip() == "0", "Failed retry")
        for name in ("versions.txt", "model-config.json", "tokenizer.sha256"):
            require(sha(main / name) == sha(root / name), "Retry build mismatch")
        origins[mode] = root
    for name in ("tokenizer.sha256", "model-config.json"):
        require(sha(main / name) == sha(controls / name), "Model control drift")
    for arm, root in origins.items():
        require(
            f"Completed {arm}" in (root / "host.log").read_text().splitlines(), "Missing " + arm
        )
        check_settings(arm, read(root / arm / "settings.json"))
    return {arm: root / arm for arm, root in origins.items()}


def reduce(main, refs, dest, retries=()):
    for name, checksum in REFERENCES.items():
        verify(refs[name], checksum)
    pins = ("VLLM_IMAGE=", "GEN_MODEL=", "GEN_REV=")

    def model(path):
        return {line for line in path.read_text().splitlines() if line.startswith(pins)}

    for archive in ("scheduling", "prefill"):
        require(
            model(refs[archive] / "models.env") == model(Path("serving/models.env")),
            "Reference model or image changed",
        )
    paths = sources(main, retries, refs["pressure"])
    tables = {}
    tables["pressure"], tables["pressure-pairs"] = pressure(refs["pressure"], paths)
    tables["restores"] = restores(refs["pressure"], refs["retry"], paths)
    tables["prefill"], tables["prefill-pairs"] = prefill(refs["prefill"], paths)
    tables["offers"], tables["scheduling"] = scheduling(refs["scheduling"], paths)
    tables["classes"] = classes(tables["offers"])
    dest.mkdir(exist_ok=True, parents=True)
    for name, rows in tables.items():
        with (dest / f"{name}.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()}
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("main", type=Path)
    parser.add_argument("dest", type=Path)
    for key in REFERENCES:
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--retry-arm", nargs=2, metavar=("ARM", "OUT"), action="append", default=[])
    args = parser.parse_args()
    reduce(
        args.main,
        {key: getattr(args, key) for key in REFERENCES},
        args.dest,
        [(arm, Path(path)) for arm, path in args.retry_arm],
    )
