"""Reduce native pressure, restoration and shape measurements from a verified snapshot."""

import argparse
import csv
import gzip
import itertools
import json
import math
import re
from pathlib import Path
from statistics import median

from prefix_cache_report import stage_metrics, total
from pressure_cases import CFG, CODES, CURRENT, LEGACY, MODES, digest, historical, shapes, trace
from report import percentile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def write(directory, name, rows):
    with (directory / f"{name}.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()})


def delta(before, after, metric):
    first = total(before, "vllm:" + metric)
    last = total(after, "vllm:" + metric)
    if last is None or first is None:
        return None
    require(last >= first, "Decreasing engine counter")
    return int(last - first)


def iterations(text):
    # vLLM engine logger, directly from the worker stdout/stderr.
    pattern = (
        r"Iteration\((\d+)\): (\d+) context requests, (\d+) context tokens, "
        r"(\d+) generation requests, (\d+) generation tokens"
    )
    steps = [tuple(map(int, t)) for t in re.findall(pattern, text)]
    require(all(b[0] == a[0] + 1 for a, b in itertools.pairwise(steps)), "Missing iteration")
    return steps


def work(stats, steps):
    expected = stats["computed_prefill_tokens"] + stats["output_tokens"] - stats["requests"]
    if not steps:
        return dict(context=None, decode=None, extra=None, max_batch=None)
    context = sum(s[2] for s in steps)
    decode = sum(s[4] for s in steps)
    extra = context + decode - expected
    require(extra >= 0, "Incomplete scheduled work")
    return dict(
        context=context, decode=decode, extra=extra, max_batch=max(i[1] + i[3] for i in steps)
    )


def pressure_retirements(blocks, evictions, requests, computed, allocated):
    """One non-reusable 32-token tail per serial offer, including the warm-up."""
    # Allocation first recycles the prior partial tail. Check conservation against
    # the full-block capacity, excluding vLLM's null block and the current tail.
    full, rem = divmod(computed - 32 * requests, 64)
    require(rem == 0 and full >= 0, "Invalid full blocks")
    retired = max(allocated + full - (blocks - 2), 0)
    require(evictions == retired + requests, "Unexpected block recycling")
    return int(retired), int(allocated + full - retired)


def scheduled_group(steps, cursor, stats, kind, final):
    """For single-token pressure, each prompt fits one scheduler iteration.
    For longer controls use decode boundaries. A trailing log flush can be incomplete.
    """
    start = cursor
    target = stats["output_tokens"] - stats["requests"]
    if kind in ("warm", "pressure"):
        cursor += stats["requests"]
        require(cursor <= len(steps), "Missing pressure iterations")
    elif target:
        count = 0
        while cursor < len(steps) and count < target:
            count += steps[cursor][4]
            cursor += 1
        if count < target and final:
            return [], cursor
        require(count == target, "Decode boundary mismatch")
    else:
        # Priming is serialized, with potentially chunked prefill.
        count = 0
        while cursor < len(steps) and count < stats["computed_prefill_tokens"]:
            count += steps[cursor][2]
            cursor += 1
        require(count == stats["computed_prefill_tokens"], "Prime boundary mismatch")
    selected = steps[start:cursor]
    require(sum(s[4] for s in selected) == target, "Missing decode work")
    return selected, cursor


def check_config(config, mode):
    model = config["model_config"]
    cache = config["cache_config"]
    scheduler = config["scheduler_config"]
    current = mode in CURRENT
    connector = (config.get("kv_transfer_config") or {}).get("kv_connector")
    require(
        model["dtype"] == "torch.bfloat16"
        and model["enforce_eager"]
        and model["max_model_len"] == (8448 if current else 33792)
        and scheduler["max_num_batched_tokens"] == 2048
        and scheduler["max_num_seqs"] == (16 if current else 256)
        and scheduler["enable_chunked_prefill"]
        and cache["block_size"] == 64
        and cache["kv_cache_memory_bytes"] == (CFG["kv_bytes"] if current else None)
        and cache["cache_dtype"] == ("fp8" if mode == "fp8" else "auto")
        and cache["enable_prefix_caching"] == (mode not in ("off", "old-off"))
        and connector == ("LMCacheMPConnector" if mode == "lmcache" else None),
        f"Unexpected engine settings for {mode}",
    )


def load(source, mode):
    config = json.loads((source / f"{mode}-settings.json").read_text())["vllm_config"]
    check_config(config, mode)
    groups = read(source / f"{mode}.jsonl")
    steps = iterations((source / f"{mode}-engine.log").read_text())
    require(steps and steps[0][0] == 0, "Missing scheduler telemetry")
    cursor = 0
    data = {}
    with gzip.open(source / f"{mode}-metrics.jsonl.gz", "rt") as stream:
        for g, line in zip(groups, stream, strict=True):
            kind, key, before, after = json.loads(line)
            require(
                (kind, key) == (g["kind"], g["key"]) and (kind, key) not in data,
                "Duplicate or misaligned group",
            )
            rows = g["rows"]
            require(math.isfinite(g["seconds"]) and g["seconds"] > 0, "Invalid duration")
            for r in rows:
                ids = [t for event in r["events"] for t in event["ids"]]
                n = 32 if kind in ("shape", "historical") else 1
                require(
                    r["ok"]
                    and r["output"] == ids
                    and len(ids) == n == r["usage"]["completion_tokens"],
                    "Incomplete stream",
                )
                require(
                    0 < r["ttft_ms"] <= r["latency_ms"] <= g["seconds"] * 1000, "Invalid latency"
                )
            stats = stage_metrics(before, after, rows)
            require(
                stats == g["stats"] and delta(before, after, "request_success_total") == len(rows),
                "Client counter mismatch",
            )
            require(
                stats["local_hit_tokens"]
                + stats["external_hit_tokens"]
                + stats["computed_prefill_tokens"]
                == stats["prompt_tokens"],
                "Unattributed prompt tokens",
            )
            require(stats["preemptions"] is not None, "Missing preemption count")
            stats["evicted"] = delta(before, after, "kv_block_lifetime_seconds_count")
            final_shape = (
                mode in CURRENT and kind == "shape" and key == "1-mixed" and g is groups[-1]
            )
            selected, cursor = scheduled_group(steps, cursor, stats, kind, final_shape)
            if kind == "pressure":
                for step, row in zip(selected, rows, strict=True):
                    usage = row["usage"]
                    require(
                        step[1] == 1
                        and step[2] + usage["prompt_tokens_details"]["cached_tokens"]
                        == usage["prompt_tokens"],
                        "Unmatched serial prefill",
                    )
                config = next(
                    line
                    for line in after.splitlines()
                    if line.startswith("vllm:cache_config_info{")
                )
                require(
                    'block_size="64"' in config
                    and f'kv_cache_memory_bytes="{CFG["kv_bytes"]}"' in config,
                    "Unexpected cache configuration",
                )
                stats["blocks"] = int(re.search(r'num_gpu_blocks="(\d+)"', config)[1])
            stats.update(work(stats, selected))
            stats["prefill_steps"] = sum(t[2] > 0 for t in selected) if selected else None
            stats["mixed_steps"] = (
                sum(t[2] > 0 and t[4] > 0 for t in selected) if selected else None
            )
            stats["schedule_digest"] = digest([step[1:] for step in selected]) if selected else None
            data[kind, key] = dict(rows=rows, seconds=g["seconds"], **stats)
    require(cursor == len(steps), "Extra engine iterations")
    return data


def compare(a, b):
    require(a["sha"] == b["sha"], "Unmatched input")
    return a["output"] != b["output"]


def correct(r):
    return r["text"].strip() == r["label"]


def pressure(data):
    results = []
    for mode in CURRENT:
        seen = set()
        allocated = 4  # The 256-token warm-up leaves four complete blocks.
        for phase, size in enumerate(CFG["working_sets"]):
            groups = [data[mode]["pressure", f"{phase}-{s}"] for s in range(CFG["sweeps"])]
            rows = [r for g in groups for r in g["rows"]]
            controls = [
                r
                for s in range(CFG["sweeps"])
                for r in data["off"]["pressure", f"{phase}-{s}"]["rows"]
            ]
            expected = [(cat, k) for p, _, cat, k in trace() if p == phase]
            require(
                expected == [(r["category"], r["item"]) for r in rows], "Pressure schedule mismatch"
            )
            first = lost = hits = partial = 0
            for r in rows:
                require(r["label"] == CODES[(7 * r["item"] + 1) % 4], "Incorrect label")
                require(r["usage"]["prompt_tokens"] == CFG["prefix"] + 32, "Prompt length")
                cached = r["usage"]["prompt_tokens_details"]["cached_tokens"]
                require(0 <= cached <= CFG["prefix"], "Unexpected reuse")
                if r["item"] not in seen:
                    require(cached == 0, "Unexpected first-use hit")
                    first += 1
                elif cached == 0:
                    lost += 1
                elif cached == CFG["prefix"]:
                    hits += 1
                else:
                    partial += 1
                seen.add(r["item"])

            def count(k, groups=groups):
                require(all(g[k] is not None for g in groups), f"Missing counter {k}")
                return int(sum(g[k] for g in groups))

            elapsed = sum(g["seconds"] for g in groups)
            require(count("local_hit_tokens") == count("api_cached_tokens"), "Hit counter mismatch")
            successful = sum(correct(r) and r["ttft_ms"] <= CFG["deadline_ms"] for r in rows)
            blocks = groups[0]["blocks"]
            retired = 0
            if mode != "off":
                for g in groups:
                    released, allocated = pressure_retirements(
                        blocks, g["evicted"], g["requests"], g["computed_prefill_tokens"], allocated
                    )
                    retired += released
            results.append(
                dict(
                    mode=mode,
                    phase=phase,
                    cache_slots=blocks * 64,
                    reusable_evictions=retired,
                    working_set=size,
                    offers=len(rows),
                    first_use=first,
                    repeat_misses=lost,
                    full_hits=hits,
                    partial_hits=partial,
                    hit_pct=100 * count("local_hit_tokens") / (len(rows) * CFG["prefix"]),
                    lifetime_events=count("evicted"),
                    preemptions=count("preemptions"),
                    hit_tokens=count("local_hit_tokens"),
                    computed=count("computed_prefill_tokens"),
                    context_scheduled=count("context"),
                    decode_scheduled=count("decode"),
                    extra=count("extra"),
                    changed=sum(compare(a, b) for a, b in zip(controls, rows, strict=True)),
                    correct=sum(map(correct, rows)),
                    on_time=sum(r["ttft_ms"] <= CFG["deadline_ms"] for r in rows),
                    correct_on_time=successful,
                    delivery_pct=100 * successful / len(rows),
                    seconds=elapsed,
                    goodput=successful / elapsed,
                    p50_ms=median(r["ttft_ms"] for r in rows),
                    p95_ms=percentile([r["ttft_ms"] for r in rows], 0.95),
                )
            )
    return results


def sweeps(data):
    """Separate first-pass carryover and later steady passes within each set size."""
    results = []
    for mode in CURRENT:
        for phase, size in enumerate(CFG["working_sets"]):
            for index in range(CFG["sweeps"]):
                g = data[mode]["pressure", f"{phase}-{index}"]
                rows = g["rows"]
                capacity = len(rows) * CFG["prefix"]
                timing = [r["ttft_ms"] for r in rows]
                results.append(
                    dict(
                        mode=mode,
                        phase=phase,
                        working_set=size,
                        sweep=index,
                        offers=len(rows),
                        seconds=g["seconds"],
                        hit_pct=100 * g["local_hit_tokens"] / capacity,
                        p50_ms=median(timing),
                        p95_ms=percentile(timing, 0.95),
                        correct=sum(map(correct, rows)),
                        **{
                            f"correct_by_{limit}_ms": sum(
                                correct(r) and r["ttft_ms"] <= limit for r in rows
                            )
                            for limit in (100, 150, 200)
                        },
                    )
                )
    return results


def paired_groups(data):
    history = json.loads(Path("experiments/phase2-output-hashes.json").read_text())
    batches = []
    original = []
    for name, batch in historical():
        past = history[name]
        require([digest(ids) for ids in batch] == past["inputs"], "Historical input changed")
        for mode in LEGACY:
            reference = data["old-off"]["historical", name]["rows"]
            live = data[mode]["historical", name]
            tag = mode.removeprefix("old-")
            require([r["sha"] for r in live["rows"]] == past["inputs"], "Unmatched replay")
            for i, (a, b) in enumerate(zip(reference, live["rows"], strict=True)):
                original.append(
                    dict(
                        group=name,
                        mode=mode,
                        suffix=i + 2,
                        cached=b["usage"]["prompt_tokens_details"]["cached_tokens"],
                        max_scheduled_batch=live["max_batch"],
                        prefill_steps=live["prefill_steps"],
                        original_change=int(past["off"][i] != past[tag][i]),
                        replay_change=int(compare(a, b)),
                        changed_from_original=int(digest(b["output"]) != past[tag][i]),
                        first_difference=next(
                            (
                                j
                                for j, (x, y) in enumerate(
                                    zip(a["output"], b["output"], strict=True), 1
                                )
                                if x != y
                            ),
                            None,
                        ),
                    )
                )
    for mode in MODES:
        base = "off" if mode in CURRENT else "old-off"
        for repeat in range(2):
            for name, inputs in shapes():
                group = ("shape", f"{repeat}-{name}")
                control = data[base][group]["rows"]
                live = data[mode][group]
                rows = live["rows"]
                require([r["sha"] for r in rows] == list(map(digest, inputs)), "Changed companions")
                focal = -1 if name == "reversed" else 0
                alone = data[mode]["shape", f"{repeat}-alone"]["rows"][0]
                first = data[mode]["shape", f"0-{name}"]["rows"]
                old = data["old-native" if mode == "bf16" else "old-off"][group]["rows"]
                bf16 = data["bf16"][group]["rows"]
                batches.append(
                    dict(
                        mode=mode,
                        repeat=repeat,
                        shape=name,
                        requests=len(rows),
                        vs_full=sum(compare(a, b) for a, b in zip(control, rows, strict=True)),
                        focal_vs_full=int(compare(control[focal], rows[focal])),
                        focal_vs_alone=int(compare(alone, rows[focal])),
                        focal_output_sha256=digest(rows[focal]["output"]),
                        vs_first=sum(compare(a, b) for a, b in zip(first, rows, strict=True))
                        if repeat
                        else None,
                        vs_older_engine=sum(compare(a, b) for a, b in zip(old, rows, strict=True))
                        if mode in ("off", "bf16")
                        else None,
                        vs_bf16=sum(compare(a, b) for a, b in zip(bf16, rows, strict=True))
                        if mode == "fp8"
                        else None,
                        cached=live["api_cached_tokens"],
                        external=live["external_hit_tokens"],
                        computed=live["computed_prefill_tokens"],
                        max_scheduled_batch=live["max_batch"],
                        prefill_steps=live["prefill_steps"],
                        mixed_steps=live["mixed_steps"],
                        schedule_sha256=live["schedule_digest"],
                        preemptions=live["preemptions"],
                        extra=live["extra"],
                    )
                )
    return original, batches


def connector(data):
    results = []
    for length in CFG["lengths"]:
        if length < 256:
            continue
        for i in range(CFG["tier_repeats"]):
            key = f"{length}-{i}"
            for stage in ("construct", "resident", "restore"):
                reference = data["old-off"][stage, key]["rows"][0]
                for mode in LEGACY:
                    group = data[mode][stage, key]
                    (row,) = group["rows"]
                    local = mode != "old-off" and stage == "resident"
                    host = stage == "restore" and mode == "lmcache"
                    require(
                        group["local_hit_tokens"] == length * local
                        and group["external_hit_tokens"] == length * host
                        and group["computed_prefill_tokens"]
                        == 32 + (0 if local or host else length),
                        "Unexpected tier attribution",
                    )
                    results.append(
                        dict(
                            length=length,
                            repeat=i,
                            stage=stage,
                            mode=mode,
                            ttft_ms=row["ttft_ms"],
                            correct=int(correct(row)),
                            changed=int(compare(row, reference)),
                            local=group["local_hit_tokens"],
                            external=group["external_hit_tokens"],
                            computed=group["computed_prefill_tokens"],
                            host_hits=group["host_tier_hit_tokens"],
                            chunks=group["host_chunks_loaded"],
                            lookup_ms=group["lookup_ms_mean"],
                            load_gbps=group["host_load_gbps_mean"],
                        )
                    )
    return results


def storage(source):
    disk = (source / "nvme.txt").read_text().startswith("instance-store")
    rows = read(source / "tier-build.jsonl")
    if disk:
        rows += read(source / "tier-restart.jsonl")
    indexed = {(r["length"], r["repeat"], r["mode"]): r for r in rows}
    require(len(indexed) == len(rows), "Duplicate storage rows")
    results = []
    for length in CFG["lengths"]:
        for i in range(CFG["tier_repeats"]):
            record = indexed.pop((length, i, "build"))
            require(record["bytes"] == length * 147456, "Unexpected KV size")
            reference = indexed[length, i, "full"]
            modes = ["full", "gpu", "ram"]
            if disk:
                modes += ["nvme"] if i else ["nvme", "restart"]
            for mode in modes:
                row = indexed.pop((length, i, mode))
                require(
                    record["sha"] == reference["sha"] == row["sha"]
                    and row["label"] == reference["label"],
                    "Mismatched prefix",
                )
                require(
                    row["action"] == ("restart" if mode == "restart" else "build"),
                    "Unexpected process",
                )
                require(
                    row["total_ms"] > 0 and row["stage_ms"] >= row["io_ms"] >= 0, "Invalid transfer"
                )
                if mode in ("nvme", "restart"):
                    require(row["io_ms"] > 0, "No direct disk read")
                results.append(
                    dict(
                        length=length,
                        repeat=i,
                        mode=mode,
                        bytes=record["bytes"],
                        encode_ms=record["encode_ms"],
                        pack_ms=record["pack_ms"],
                        d2h_ms=record["d2h_ms"],
                        save_ms=record["save_ms"],
                        direct_read_ms=row["io_ms"],
                        stage_ms=row["stage_ms"],
                        h2d_ms=row["h2d_ms"],
                        forward_ms=row["forward_ms"],
                        total_ms=row["total_ms"],
                        speedup=reference["total_ms"] / row["total_ms"],
                        changed=int(row["token"] != reference["token"]),
                        correct=int(correct(row)),
                    )
                )
    require(not indexed, "Unexpected storage rows")
    return results


def sources(source, retries):
    """Keep verified invocations separate and never replace a complete control."""
    paths = dict.fromkeys(MODES, source)
    for arm, directory in retries:
        require(arm in LEGACY and paths[arm] == source, "Duplicate or unknown retry")
        require((directory / "exit-code.txt").read_text().strip() == "0", "Retry did not complete")
        require(
            f"Failed {arm}" in (source / "host.log").read_text().splitlines(),
            "Original arm did not fail",
        )
        for name in ("model-config.json", "tokenizer.sha256", "old-version.txt"):
            require(
                (directory / name).read_bytes() == (source / name).read_bytes(),
                "Retry version mismatch",
            )
        paths[arm] = directory
    return paths


def reduce(source, dest, retries=()):
    data = {mode: load(path, mode) for mode, path in sources(source, retries).items()}
    dest.mkdir(exist_ok=True, parents=True)
    write(dest, "pressure", pressure(data))
    write(dest, "sweeps", sweeps(data))
    original, batches = paired_groups(data)
    write(dest, "historical", original)
    write(dest, "shapes", batches)
    write(dest, "connector", connector(data))
    write(dest, "tiers", storage(source))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("dest", type=Path)
    cli.add_argument("--retry", nargs=2, metavar=("ARM", "OUT"), action="append", default=[])
    args = cli.parse_args()
    reduce(args.source, args.dest, [(arm, Path(out)) for arm, out in args.retry])
