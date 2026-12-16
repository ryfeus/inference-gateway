"""Verify and reduce the paired single-L4 residency trial. No provider access."""

import argparse
import csv
import gzip
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from prefix_cache_report import total
from pressure_report import iterations, read, require, write
from report import percentile
from residency_cases import ARMS, KV_BYTES, LIMITS, SEEDS, digest

INPUTS = json.loads(Path("experiments/residency-inputs.json").read_text())
FIELDS = ("name", "at", "role", "outputs", "label", "prompt", "sha")


def verify_archive(root, expected_exit=0):
    files = set()
    for line in (root / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split("  ", 1)
        path = (root / name).resolve()
        require(path.is_relative_to(root.resolve()) and path not in files, "Invalid archive path")
        require(
            hashlib.sha256(path.read_bytes()).hexdigest() == expected, f"Checksum error: {name}"
        )
        files.add(path)
    actual = {p.resolve() for p in root.rglob("*") if p.is_file() and p.name != "SHA256SUMS"}
    require(files == actual, "Manifest does not cover the complete archive")
    require(int((root / "exit-code.txt").read_text()) == expected_exit, "Unexpected exit status")
    require(
        (root / "model.sha256").read_text().split()[0]
        == "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
        "Tokenizer",
    )
    for name in ("models.env", "phase2.env"):
        require((root / name).read_bytes() == (Path("serving") / name).read_bytes(), "Image drift")
    require(
        digest(json.loads((root / "residency-window.json").read_text()))
        == "76cb97be6ba3245ed35231fc98ec85eec567144a2be6208634087ccb1a0f1495",
        "Window drift",
    )


def check_engine(folder, arm):
    cfg = json.loads((folder / "settings.json").read_text())["vllm_config"]
    model, cache, sched = (cfg[k + "_config"] for k in ("model", "cache", "scheduler"))
    require(
        model["dtype"] == "torch.bfloat16"
        and model["enforce_eager"]
        and model["max_model_len"] == 16640
        and cache["block_size"] == 64
        and cache["kv_cache_memory_bytes"] == KV_BYTES
        and cache["cache_dtype"] == "auto"
        and cache["enable_prefix_caching"] == (arm not in ("off", "old-off"))
        and sched["max_num_batched_tokens"] == 2048
        and sched["max_num_seqs"] == 1
        and sched["enable_chunked_prefill"]
        and (cfg.get("kv_transfer_config") or {}).get("kv_connector")
        == ("LMCacheMPConnector" if arm == "lmcache" else None),
        f"Engine settings: {arm}",
    )
    if arm == "lmcache":
        extra = cfg["kv_transfer_config"]["kv_connector_extra_config"]
        require(extra.get("lmcache.mp.use_vmm_api") is False, "Unexpected IPC mode")
        probe = json.loads((folder / "connector.json").read_text())
        require(
            probe["version"].split("+")[0] == "0.5.9"
            and probe["status"] in (404, 405)
            and "/pin" not in probe["routes"]
            and "/cache/clear" in probe["routes"],
            "Unverified MP capabilities",
        )


def change(before, after, key, **labels):
    a, b = (total(t, key, **labels) for t in (before, after))
    require(b is not None and a is not None and b >= a and (b - a).is_integer(), f"Counter: {key}")
    return int(b - a)


def score(row, before, after):
    sent, end = row["sent"], row["end"]
    response = row["response"]
    require(0 <= row["at"] <= sent < end, "Invalid offer time")
    good = response["ok"]
    require(change(before, after, "vllm:request_success_total") == int(good), "Request count")
    by_source = [
        change(before, after, "vllm:prompt_tokens_by_source_total", source=source)
        for source in ("local_compute", "local_cache_hit", "external_kv_transfer")
    ]
    computed, local, remote = by_source
    require(
        change(before, after, "vllm:request_prefill_kv_computed_tokens_sum") == computed
        and change(before, after, "vllm:prefix_cache_hits_total") == local
        and change(before, after, "vllm:external_prefix_cache_hits_total") == remote
        and change(before, after, "vllm:num_preemptions_total") == 0,
        "Counter disagreement",
    )
    item = dict(
        name=row["name"],
        role=row["role"],
        at=row["at"],
        queue=sent - row["at"],
        service=end - sent,
        completion=end - row["at"],
        prompt=row["prompt"],
        computed=computed,
        local=local,
        remote=remote,
        output=0,
        ttft=None,
        gaps=[],
        ok=int(good),
        valid=0,
        useful=0,
        output_sha=None,
    )
    if not good:
        return item
    usage = response["usage"]
    require(
        change(before, after, "vllm:generation_tokens_total")
        == change(before, after, "vllm:request_generation_tokens_sum")
        == usage["completion_tokens"],
        "Output counter disagreement",
    )
    events = [e for e in response["events"] if e["ids"]]
    ids = [i for e in events for i in e["ids"]]
    require(
        usage["completion_tokens"] == len(ids) == row["outputs"]
        and usage["prompt_tokens"] == row["prompt"] == sum(by_source)
        and usage["prompt_tokens_details"]["cached_tokens"] == local + remote,
        "Usage mismatch",
    )
    times = [e["ms"] / 1000 for e in events]
    require(
        times == sorted(times) and 0 < times[0] <= times[-1] <= item["service"] + 0.001,
        "Stream timing",
    )
    require(len(times) == len(ids), "Coalesced output timing")
    ttft = times[0] + item["queue"]
    valid = row["label"] is None or row["first"] == row["label"]
    limits = LIMITS["routing" if row["role"] == "hot" else "interactive"]
    useful = (
        valid
        and row["role"] != "refresh"
        and ttft <= limits["ttft_s"]
        and item["completion"] <= limits["completion_s"]
    )
    return dict(
        item,
        output=len(ids),
        output_sha=digest(ids),
        ttft=ttft,
        gaps=[b - a for a, b in zip(times, times[1:], strict=False)],
        valid=int(valid),
        useful=int(useful),
    )


def check_pool(arm, tag, group, pool):
    length = int(tag.split("-")[-1])
    target = group["target"]
    require(
        target == pool["target"]
        and target["tag"] == tag
        and target["length"] == length
        and target["protect"] == (arm == "hold"),
        "Pool target mismatch",
    )
    held = length // 64 if arm == "hold" else 0
    require(
        pool["blocks"] == 513
        and pool["held"] == held
        and pool["free_after"] == 512
        and pool["free_before"] == 512 - held,
        "Reservation mismatch",
    )
    require(
        pool["evicted"] == 0 if arm in ("off", "old-off") else pool["evicted"] > 0,
        "Unexpected reusable eviction count",
    )
    if arm == "hold":
        probe = group["probe"]
        key = next(r for r in group["rows"] if r["role"] == "hot")
        require(
            probe["ok"]
            and probe["usage"]["prompt_tokens_details"]["cached_tokens"] == 0
            and probe["usage"]["prompt_tokens"] == key["prompt"]
            and probe["usage"]["completion_tokens"] == 1,
            "Post-release probe",
        )
        return key["prompt"]
    return 0


def check_offers(arm, tag, rows):
    desc = [{k: r[k] for k in FIELDS} for r in rows]
    key = "refresh" if arm == "refresh" else "offers"
    require(digest(desc) == INPUTS[tag][key], f"Unexpected or duplicate offers: {arm} {tag}")
    require(
        all(a["end"] <= b["sent"] for a, b in zip(rows, rows[1:], strict=False)), "Overlapping FIFO"
    )


def device(file):
    samples = []
    with file.open() as f:
        reader = csv.reader(f)
        next(reader)
        for stamp, util, _memory in reader:
            when = datetime.strptime(stamp, "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=UTC)
            samples.append((when.timestamp(), float(util) / 100))
    return samples


def busy(samples, start, end):
    # Each reading describes recent device activity. Weight it by overlap
    # with the service interval, partitioning at the sample midpoints.
    return sum(max(0, min(end, t + 0.05) - max(start, t - 0.05)) * u for t, u in samples)


def check_steps(steps, requests):
    """Distinguish an absent log suffix from missing work inside the run."""
    expected = []
    last = 0
    for computed, output in requests:
        last = len(expected)
        while computed > 0:
            chunk = min(computed, 2048)
            expected.append((1, chunk, 0, 0))
            computed -= chunk
        expected.extend([(0, 0, 1, 1)] * max(output - 1, 0))
    require(
        len(steps) >= last and len(steps) <= len(expected), "Missing or extra scheduler requests"
    )
    for index, step in enumerate(steps):
        require(step == (index, *expected[index]), f"Scheduler mismatch at {index}")
    return sum(s[1] + s[3] for s in expected)


def host_overlap(items, counters):
    """LMCache loads whole chunks starting at the previous local chunk boundary."""
    overlap = sum(r["local"] % 256 for r in items if r["remote"])
    loaded = sum(r["remote"] for r in items) + overlap
    require(
        loaded
        == (counters["num_chunks_loaded"] or 0) * 256
        == (counters["lookup_hit_l1_tokens"] or 0),
        "Unreconciled host reads",
    )
    return overlap


def load_arm(folder, arm, samples):
    check_engine(folder, arm)
    records = read(folder / "pool.jsonl")
    steps = iterations((folder / "engine.log").read_text())
    warm = json.loads((folder / "warm.json").read_text())
    require(
        warm["ok"]
        and warm["usage"]["prompt_tokens"] == 288
        and warm["usage"]["completion_tokens"] == 4,
        "Invalid warm-up",
    )
    requests = [(288, 4)]
    segments = []
    for tag, pool in zip(INPUTS, records, strict=True):
        kind, seed, length = tag.split("-")
        with gzip.open(folder / f"{tag}.json.gz", "rt") as f:
            group = json.load(f)
        rows, metrics = group["rows"], group["metrics"]
        check_offers(arm, tag, rows)
        probe = check_pool(arm, tag, group, pool)
        start = group["start"]
        end = rows[-1]["end"]
        window = [(t, u) for t, u in samples if start - 0.1 < t < start + end + 0.1]
        require(len(window) >= end * 7, "Incomplete device samples")
        items = []
        for row, a, b in zip(rows, metrics[:-1], metrics[1:], strict=True):
            item = score(row, a, b)
            item["gpu"] = busy(window, start + row["sent"], start + row["end"])
            require(arm == "lmcache" or not item["remote"], "Unexpected remote hit")
            require(arm not in ("off", "old-off") or not item["local"], "Cache off hit")
            items.append(item)
            requests.append((item["computed"], item["output"]))
        if probe:
            requests.append((probe, 1))
        l1 = {}
        for name in ("num_chunks_loaded", "l1_evicted_chunks", "lookup_hit_l1_tokens"):
            a, b = [total(x, "lmcache_mp_" + name + "_total") for x in group["host"]]
            l1[name] = int(b - (a or 0)) if b is not None else None
        segments.append(
            dict(
                arm=arm,
                workload=kind,
                seed=int(seed),
                length=int(length),
                seconds=end,
                evicted=pool["evicted"],
                held=pool["held"],
                host_overlap=host_overlap(items, l1),
                **l1,
                items=items,
            )
        )
    require(
        steps and steps[0][0] == 0 and max(s[1] + s[3] for s in steps) == 1, "Missing serial log"
    )
    expected = check_steps(steps, requests)
    scheduled = sum(s[2] + s[4] for s in steps)
    return segments, dict(
        arm=arm,
        steps=len(steps),
        expected=expected,
        scheduled=scheduled,
        difference=scheduled - expected,
        pool_sha256=hashlib.sha256((folder / "block_pool.txt").read_bytes()).hexdigest(),
    )


def summary(segments, role):
    items = [
        r
        for s in segments
        for r in s["items"]
        if (r["role"] != "refresh" if role == "all" else r["role"] == role)
    ]
    seconds = sum(s["seconds"] for s in segments)
    ttft = [r["ttft"] * 1000 for r in items if r["ttft"] is not None]
    gaps = [g * 1000 for r in items for g in r["gaps"]]
    sums = {
        k: sum(r[k] for r in items)
        for k in (
            "ok",
            "valid",
            "useful",
            "prompt",
            "computed",
            "local",
            "remote",
            "output",
            "service",
            "gpu",
        )
    }
    return dict(
        role=role,
        offers=len(items),
        seconds=seconds,
        **sums,
        fraction=sums["useful"] / len(items),
        rate=sums["useful"] / seconds,
        ttft50_ms=percentile(ttft, 0.5),
        ttft95_ms=percentile(ttft, 0.95),
        gap50_ms=percentile(gaps, 0.5),
        gap95_ms=percentile(gaps, 0.95),
        queue_s=sum(r["queue"] for r in items),
        local_requests=sum(r["local"] > 0 for r in items),
        restores=sum(r["remote"] > 0 for r in items),
    )


def comparisons(rows):
    data = {(r["workload"], r["arm"], r["repeat"], r["role"]): r for r in rows}
    table = []
    for workload in ("synthetic", "public"):
        for arm, control in (("refresh", "native"), ("hold", "native"), ("lmcache", "old-native")):

            def differences(field, role="all", workload=workload, arm=arm, control=control):
                return [
                    data[workload, arm, i, role][field] - data[workload, control, i, role][field]
                    for i in SEEDS
                ]

            delta = median(differences("fraction"))
            gain = median(differences("rate"))
            other = sum(differences("useful", "other"))
            table.append(
                dict(
                    workload=workload,
                    arm=arm,
                    vs=control,
                    median_points=100 * delta,
                    median_rate=gain,
                    net_hot=sum(differences("useful", "hot")),
                    net_other=other,
                    delivery_win=delta > 0 and gain > 0 and other >= 0,
                )
            )
    return table


def archive_layout(root, completion):
    """Accept a full run or the two unstarted arms of the documented startup failure."""
    sources = dict.fromkeys(ARMS, root)
    if not completion:
        verify_archive(root)
        return sources
    verify_archive(root, 1)
    failure = root / "lmcache"
    log = (failure / "engine.log").read_text()
    require(
        "enable_extensible_kv_cache" in log
        and "kv_cache_memory_bytes" in log
        and not list(failure.glob("*.json*"))
        and not (root / "old-off").exists(),
        "Cannot replace a scored arm",
    )
    for name, other in zip(("old-off", "lmcache"), completion, strict=True):
        verify_archive(other)
        require([a for a in ARMS if (other / a).exists()] == [name], "Duplicate or wrong arm")
        for file in ("model.sha256", "model-config.json", "gpu.txt", "residency-window.json"):
            require((root / file).read_bytes() == (other / file).read_bytes(), "Unmatched recovery")
        sources[name] = other
    return sources


def reduce_trial(root, out, completion=None):
    sources = archive_layout(root, completion)
    samples = {p: device(p / "device.csv") for p in set(sources.values())}
    schedules = []
    rows = []
    details = []
    returns = []
    inputs = {}
    for arm in ARMS:
        source = sources[arm]
        segments, schedule = load_arm(source / arm, arm, samples[source])
        schedules.append(schedule)
        for segment in segments:
            meta = {k: v for k, v in segment.items() if k != "items"}
            offers = [r for r in segment["items"] if r["role"] != "refresh"]
            key = (segment["workload"], segment["seed"], segment["length"])
            if arm in ("off", "old-off"):
                inputs[key] = [r["output_sha"] for r in offers]
            same = sum(
                a["ok"] and a["output_sha"] == b for a, b in zip(offers, inputs[key], strict=True)
            )
            details.append(
                dict(
                    **meta,
                    offers=len(offers),
                    matched_off=same,
                    useful=sum(r["useful"] for r in offers),
                    remote=sum(r["remote"] for r in offers),
                )
            )
            if segment["workload"] == "synthetic":
                for r in segment["items"]:
                    if r["role"] != "hot":
                        continue
                    returns.append(
                        dict(
                            arm=arm,
                            seed=segment["seed"],
                            length=segment["length"],
                            query=r["name"],
                            gpu_tokens=r["local"],
                            external_tokens=r["remote"],
                            full_local=r["local"] == segment["length"],
                            ttft_s=r["ttft"],
                            queue_s=r["queue"],
                            completion_s=r["completion"],
                            useful=r["useful"],
                        )
                    )
        for workload in ("synthetic", "public"):
            for seed in (*SEEDS, "pooled"):
                selected = [
                    s
                    for s in segments
                    if s["workload"] == workload and (seed == "pooled" or s["seed"] == seed)
                ]
                for role in ("all", "hot", "other", "refresh"):
                    if role == "refresh" and arm != "refresh":
                        continue
                    rows.append(
                        dict(arm=arm, workload=workload, repeat=seed, **summary(selected, role))
                    )
    for arms in (ARMS[:4], ARMS[4:]):
        require(
            len({r["pool_sha256"] for r in schedules if r["arm"] in arms}) == 1,
            "Unmatched block pool builds",
        )
    out.mkdir(parents=True, exist_ok=True)
    for name, table in (
        ("delivery", rows),
        ("segments", details),
        ("hot", returns),
        ("schedules", schedules),
        ("paired", comparisons(rows)),
    ):
        write(out, name, table)
    for s in schedules:
        if s["difference"]:
            print(f"Scheduler log discrepancy in {s['arm']}: {s['difference']} positions")
    for row in comparisons(rows):
        print(row)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--completion", nargs=2, type=Path, metavar=("OLD_OFF", "LMCACHE"))
    args = cli.parse_args()
    reduce_trial(args.archive, args.output, args.completion)
