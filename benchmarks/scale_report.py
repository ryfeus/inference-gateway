"""Offline evidence audit and reduction for the Phase 26 single-worker trial."""

import argparse
import csv
import hashlib
import json
import tarfile
from itertools import pairwise
from pathlib import Path
from statistics import median

import overload
import prefill_contention as prefill
from cost_report import track
from fleet_calibration import sha
from fleet_report import write
from overload_report import trace_data
from prefill_report import times
from prefix_cache import body, tokens
from prefix_cache_report import kv_bytes, stage_metrics, total
from report import percentile
from scale_trial import BUDGETS, CACHE, CAP, REPEATS, SPEC, layout, order, require, settings
from split_report import manifest

RATE = 2.24208
L4_PREFILL = Path("results/2026-12-09-l4-prefill")
L4_PREFIX = Path("results/2026-12-09-l4-prefix-cache")
L4_RAMP = Path("results/2026-12-10-l4-overload")
L4_CONTROL = Path("experiments/phase26-l4-prefill.csv")


def read(path):
    return json.loads(path.read_bytes())


def records(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def p95(data):
    return percentile(list(data), 0.95)


def verdict(signs):
    """Positive means the registered direction, zero a tie or mixed endpoints."""
    if set(signs) != {*REPEATS, "pooled"} or None in signs.values():
        return "untested"
    for direction, status in ((1, "confirmed"), (-1, "reversed")):
        if signs["pooled"] == direction and sum(signs[i] == direction for i in REPEATS) >= 2:
            return status
    return "weakened"


def verified_tier(mode, n, metrics):
    if mode not in SPEC["cache_modes"]:
        return False
    local = n if mode == "native" else 0
    host = n if mode == "lmcache" else 0
    return (
        metrics["requests"] == 1
        and metrics["prompt_tokens"] == n + CACHE["suffix_tokens"]
        and metrics["output_tokens"] == CACHE["output_tokens"]
        and metrics["local_hit_tokens"] == local
        and metrics["external_hit_tokens"] == host
        and metrics["computed_prefill_tokens"] == metrics["prompt_tokens"] - local - host
        and metrics["api_cached_tokens"] == local + host
        and metrics["preemptions"] == 0
        and (
            not host
            or (
                metrics["host_tier_hit_tokens"] == n
                and metrics["host_chunks_loaded"] == n // CACHE["chunk_size"]
            )
        )
    )


def digest(value):
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def counters(folder, rows):
    before, after = ((folder / f"{label}.prom").read_text() for label in ("before", "after"))
    metrics = stage_metrics(before, after, rows)

    def delta(key):
        a, b = (total(text, "vllm:" + key) for text in (before, after))
        require(a is not None and b is not None and b >= a, "Counter missing or reset")
        return b - a

    require(delta("request_success_total") == len(rows), "Wrong completion count")
    require(delta("generation_tokens_total") == metrics["output_tokens"], "Wrong output volume")
    return metrics, delta("request_queue_time_seconds_sum")


def stream(raw, payload, expected):
    ids = [n for e in raw["events"] for n in e["ids"]]
    require(
        raw["ok"]
        and raw["usage"]["prompt_tokens"] == expected
        and raw["usage"]["completion_tokens"] == len(ids) == payload["max_tokens"]
        and raw["ttft_ms"] == raw["events"][0]["ms"]
        and all(
            a <= b for a, b in pairwise([0, *(e["ms"] for e in raw["events"]), raw["latency_ms"]])
        ),
        "Invalid stream, usage or clock",
    )
    key = digest(payload.get("prompt", payload.get("messages")))
    require(raw["input_sha256"] == key, "Input identity drift")
    return key, digest(ids)


def gaps(raw, left=float("-inf"), right=float("inf")):
    return [
        1000 * (b - a)
        for (a, n), (b, m) in pairwise(times(raw))
        if n == m == 1 and b > left and a < right
    ]


def offer(
    work,
    arm,
    rep,
    group,
    kind,
    seq,
    raw,
    payload,
    expected,
    elapsed,
    *,
    left=float("-inf"),
    right=float("inf"),
    job=None,
):
    valid = raw is not None
    key = digest(payload.get("prompt", payload.get("messages")))
    output = first = end = cached = None
    intervals = []
    if valid:
        key, output = stream(raw, payload, expected)
        first, end = raw["ttft_ms"], raw["latency_ms"]
        cached = (raw["usage"].get("prompt_tokens_details") or {}).get("cached_tokens")
        intervals = gaps(raw, left, right)
    limits = overload.CFG["classes"][kind if job else "interactive"]
    if job and valid:
        first = 1000 * (job["first"] - job["arrival"])
        end = 1000 * (job["finish"] - job["arrival"])
    won = valid and first <= 1000 * limits["ttft_s"] and end <= 1000 * limits["completion_s"]
    return dict(
        workload=work,
        policy=arm,
        repeat=rep,
        group=group,
        kind=kind,
        seq=seq,
        input_sha256=key,
        output_sha256=output,
        input_tokens=expected,
        requested_output=payload["max_tokens"],
        state=job["state"] if job else "completed",
        reason=job.get("reason") if job else None,
        arrival_s=job["arrival"] if job else None,
        dispatch_s=job.get("dispatch") if job else None,
        cached=cached,
        valid=int(valid),
        wins=int(won),
        ttft_ms=first,
        completion_ms=end,
        single_gaps=len(intervals),
        gap_p95_ms=p95(intervals),
        gap_max_ms=max(intervals, default=None),
        seconds=elapsed,
        intervals=intervals,
    )


def window(mixed, release):
    for row in mixed["incumbents"]:
        issued = sum(k for t, k in times(row) if t <= release)
        require(
            prefill.CFG["release_after_tokens"] <= issued < prefill.CFG["incumbent_output_tokens"],
            "Bad release barrier",
        )
    require(min(r["start_s"] for r in mixed["arrivals"]) >= release, "Premature arrival")
    right = max(times(r)[0][0] for r in mixed["arrivals"])
    return right - release


def prefill_rows(base, arm, burst):
    budget = BUDGETS[arm]
    root = base / prefill.label(
        next(e for e in prefill.CFG["engines"] if e["budget"] == budget and e["slots"] == 8)
    )
    offers, groups = [], []
    for rep in REPEATS:
        mixed = root / f"c4-r{rep}-mixed"
        duration = window(read(mixed / "streams.json"), read(mixed / "group.json")["release_s"])
        inc, _ = prefill.payloads(4, rep)
        arr = [body(tokens(burst, rep, 2 + i)) for i in range(4)]
        for name, count in [("mixed", 4), ("solo", 0), ("quiet", 4)]:
            folder = root / f"c{count}-r{rep}-{name}"
            group = read(folder / "group.json")
            data = read(folder / "streams.json")
            require(
                (group["condition"], group["repeat"], group["incumbents"]) == (name, rep, count),
                "Wrong prefill cell",
            )
            rows = data["incumbents"] + data["arrivals"]
            start = min(r["start_s"] for r in rows)
            seconds = max(r["start_s"] + r["latency_ms"] / 1000 for r in rows) - start
            metrics, queue = counters(folder, rows)
            require(
                metrics["local_hit_tokens"] == metrics["external_hit_tokens"] == 0
                and metrics["computed_prefill_tokens"]
                == group["computed_tokens"]
                >= metrics["prompt_tokens"]
                == group["prompt_tokens"],
                "Unverified full prefill",
            )
            groups.append(cell("prefill", arm, rep, name, seconds, metrics, queue))
            for role, requests in (
                ("incumbents", inc[:count]),
                ("arrivals", [] if name == "quiet" else arr),
            ):
                for i, (raw, payload) in enumerate(zip(data[role], requests, strict=True)):
                    left = group["release_s"] if role == "incumbents" else float("-inf")
                    right = left + duration if role == "incumbents" else float("inf")
                    offers.append(
                        offer(
                            "prefill",
                            arm,
                            rep,
                            name,
                            role,
                            i,
                            raw,
                            payload,
                            112 if role == "incumbents" else len(payload["prompt"]),
                            seconds,
                            left=left,
                            right=right,
                        )
                    )
    return offers, groups


def cell(work, arm, rep, group, seconds, m, queue, verified=True, scheduled=None):
    return dict(
        workload=work,
        policy=arm,
        repeat=rep,
        group=group,
        seconds=seconds,
        completed=m["requests"],
        prompt=m["prompt_tokens"],
        output=m["output_tokens"],
        gpu_hits=m["local_hit_tokens"],
        host_hits=m["external_hit_tokens"],
        computed=m["computed_prefill_tokens"],
        preemptions=m["preemptions"],
        host_chunks=m.get("host_chunks_loaded"),
        host_bytes=(
            m["host_chunks_loaded"] * CACHE["chunk_size"] * SPEC["bytes_per_token"]
            if m.get("host_chunks_loaded") is not None
            else None
        ),
        queue_s=queue,
        verified=int(verified),
        scheduled=scheduled,
        instance_usd=seconds * RATE / 3600,
    )


def cache_rows(root, arm, frozen):
    offers, groups = [], []
    for rep in REPEATS:
        for n in frozen["lengths"]:
            for suffix, stage in enumerate(("prime", "return")):
                folder = root / arm / f"{rep}-{n}" / stage
                raw = read(folder / "request.json")
                m, queue = counters(folder, [raw])
                require(m == read(folder / "counters.json"), "Changed cache counters")
                ok = verified_tier("off" if not suffix else arm, n, m)
                sec = raw["latency_ms"] / 1000
                groups.append(cell("cache", arm, rep, f"{stage}-{n}", sec, m, queue, ok))
                item = offer(
                    "cache",
                    arm,
                    rep,
                    f"{stage}-{n}",
                    "interactive",
                    0,
                    raw,
                    body(tokens(n, rep, suffix)),
                    n + CACHE["suffix_tokens"],
                    sec,
                )
                offers.append(item)
    return offers, groups


def audit_admission(rows, cap):
    """Replay the outstanding-work and queue gates at the observed decision times."""
    prior = []
    for seq, row in enumerate(rows):
        require(
            row["seq"] == seq and row["arrival"] <= row["seen"] <= row["finish"],
            "Invalid offer order",
        )
        pending = [r for r in prior if r["finish"] > row["seen"]]
        expected = None
        if cap is not None:
            if len(pending) >= overload.CFG["dispatch_slots"] + overload.CFG["waiting_limit"]:
                expected = "queue_full"
            elif sum(r["input"] + r["output"] for r in [*pending, row]) > cap:
                expected = "token_budget"
        if expected:
            require(
                row["state"] == "rejected" and row.get("reason") == expected,
                "Incorrect refusal or outstanding reservation",
            )
        else:
            require(row["state"] == "completed", "Missing admission")
            if cap is not None:
                running = sum(r["finish"] > row["dispatch"] for r in prior)
                require(running < overload.CFG["dispatch_slots"], "Dispatch limit exceeded")
            prior.append(row)


def ramp_rows(root, frozen):
    offers, groups = [], []
    for rep in REPEATS:
        jobs = overload.workload(rep)
        for arm in order(rep):
            folder = root / "ramp" / f"{rep}-{arm}"
            cap = {"unbounded": None, "original": CAP, "scaled": frozen["scaled"]}[arm]
            require(
                read(folder / "admission.json") == dict(limit=cap, repeat=rep, policy=arm),
                "Changed cap",
            )
            tr, rows, _, _, obs = trace_data(folder)
            audit_admission(rows, cap)
            require(
                tr["repeat"] == rep
                and tr["policy"] == ("token-budget" if cap else "unbounded")
                and tr["horizon"]
                == max(list(overload.stages())[-1][-1], max(r["finish"] for r in rows)),
                "Changed ramp",
            )
            elapsed = tr["horizon"]
            for job, ref in zip(rows, jobs, strict=True):
                require(all(job[k] == ref[k] for k in ref if k != "payload"), "Unmatched ramp")
                raw = None
                if job["state"] == "completed":
                    raw = read(folder / f"stream-{job['seq']:02d}.json")
                    raw["input_sha256"] = job["sha256"]
                entry = offer(
                    "ramp",
                    arm,
                    rep,
                    "ramp",
                    job["kind"],
                    job["seq"],
                    raw,
                    ref["payload"],
                    job["input"],
                    elapsed,
                    job=job,
                )
                require(entry["wins"] == job["slo_met"], "Deadline mismatch")
                offers.append(entry)
            count = sum(r["state"] == "completed" for r in rows)
            measure = dict(
                requests=count,
                prompt_tokens=obs["input_tokens"],
                output_tokens=sum(r["output"] for r in rows if r["state"] == "completed"),
                local_hit_tokens=obs["cached"],
                external_hit_tokens=0,
                computed_prefill_tokens=obs["computed"],
                preemptions=obs["preemptions"],
            )
            groups.append(
                cell(
                    "ramp",
                    arm,
                    rep,
                    "ramp",
                    elapsed,
                    measure,
                    obs["engine_queue_mean_s"] * count,
                    scheduled=obs["context_steps_tokens"] + obs["decode_steps_tokens"],
                )
            )
    return offers, groups


def summaries(offers):
    cells = {}
    for r in offers:
        for rep in (r["repeat"], "pooled"):
            for kind in (r["kind"], "all"):
                key = (r["workload"], r["policy"], rep, r["group"], kind)
                cells.setdefault(key, []).append(r)
    for (work, arm, rep, group, kind), rs in cells.items():
        sec = sum({r["repeat"]: r["seconds"] for r in rs}.values())
        wins = sum(r["wins"] for r in rs)
        valid = sum(r["valid"] for r in rs)
        # stream() checks the exact output length of each completed request.
        timely_tokens = sum(r["requested_output"] for r in rs if r["wins"])
        cost = sec * RATE / 3600
        intervals = [g for r in rs for g in r["intervals"]]
        first = [r["ttft_ms"] for r in rs if r["valid"]]
        end = [r["completion_ms"] for r in rs if r["valid"]]
        yield dict(
            phase="26",
            workload=work,
            policy=arm,
            repeat=rep,
            group=group,
            kind=kind,
            offers=len(rs),
            valid=valid,
            wins=wins,
            attainment=wins / len(rs),
            rejected=sum(r["state"] == "rejected" for r in rs),
            cancelled=sum(r["state"] == "cancelled" for r in rs),
            seconds=sec,
            answers_s=wins / sec,
            instance_usd=cost,
            usd_per_win=cost / wins if wins else None,
            timely_output_tokens=timely_tokens,
            timely_output_tokens_s=timely_tokens / sec,
            usd_per_1k_timely_output=1000 * cost / timely_tokens if timely_tokens else None,
            ttft_median_ms=median(first) if first else None,
            ttft_p95_ms=p95(first),
            completion_p95_ms=p95(end),
            gap_p95_ms=p95(intervals),
            gap_max_ms=max(intervals, default=None),
            single_gaps=len(intervals),
        )


def historical_prefill(path, dest):
    manifest(path)
    source = records(L4_PREFILL / "repeats.csv")
    compact = []
    for arm in BUDGETS:
        offers, _ = prefill_rows(path, arm, 8192)
        for r in summaries(offers):
            if r["group"] != "mixed" or r["kind"] == "all":
                continue
            metric = "gap_p95_ms" if r["kind"] == "incumbents" else "ttft_p95_ms"
            if r["repeat"] != "pooled":
                key = "mixed_p95_ms" if r["kind"] == "incumbents" else "burst_ttft_p95_ms"
                (ref,) = (
                    s
                    for s in source
                    if s["slots"] == "8"
                    and s["budget"] == arm
                    and s["chunked"] == str(arm != "16384")
                    and s["repeat"] == str(r["repeat"])
                )
                require(abs(r[metric] - float(ref[key])) < 1e-6, "Historical prefill mismatch")
            compact.append(dict(policy=arm, repeat=r["repeat"], metric=metric, value=r[metric]))
    write(dest, compact)


def comparison(rows, groups, frozen):
    lookup = {(r["workload"], r["policy"], r["repeat"], r["group"], r["kind"]): r for r in rows}
    require(len(lookup) == len(rows), "Duplicate summary")
    reference = {
        (r["policy"], r["repeat"], r["metric"]): float(r["value"]) for r in records(L4_CONTROL)
    }
    cache = records(L4_PREFIX / "prefix-cache.csv")
    loads = records(L4_RAMP / "repeats.csv")

    def ratio(test, rep, metric, a, b, ra, rb):
        return dict(
            test=test,
            repeat=rep,
            metric=metric,
            baseline=a,
            candidate=b,
            ratio=b / a if a and b is not None else None,
            l4_baseline=ra,
            l4_candidate=rb,
            l4_ratio=rb / ra if ra else None,
        )

    for rep in (*REPEATS, "pooled"):
        paired = list(REPEATS) if rep == "pooled" else [rep]
        for arm in ("512", "2048"):
            for kind, m in (("incumbents", "gap_p95_ms"), ("arrivals", "ttft_p95_ms")):
                a, b = (lookup["prefill", p, rep, "mixed", kind][m] for p in ("16384", arm))
                ra, rb = (reference[p, str(rep), m] for p in ("16384", arm))
                yield ratio("prefill-" + arm, rep, m, a, b, ra, rb)
        for n in [*frozen["lengths"], "all"]:
            lengths = frozen["lengths"] if n == "all" else [n]
            values = {}
            past = {}
            for mode, stage in (("native", "resident-c1"), ("lmcache", "probe"), ("off", "probe")):
                cells = [
                    g
                    for g in groups
                    if g["workload"] == "cache"
                    and g["policy"] == mode
                    and g["repeat"] in paired
                    and g["group"]
                    in {f"{st}-{length}" for st in ("prime", "return") for length in lengths}
                ]
                valid = len(cells) == 2 * len(lengths) * len(paired) and all(
                    c["verified"] for c in cells
                )
                values[mode] = (
                    median(
                        lookup["cache", mode, i, f"return-{size}", "all"]["ttft_median_ms"]
                        for size in lengths
                        for i in paired
                    )
                    if valid
                    else None
                )
                past[mode] = median(
                    float(c["ttft_ms_median"])
                    for c in cache
                    if c["mode"] == mode
                    and int(c["prefix_tokens"]) in lengths
                    and int(c["repeat"]) in paired
                    and c["stage"] == stage
                )
            for control, policy in (("lmcache", "native"), ("off", "lmcache")):
                yield ratio(
                    f"cache-{n}",
                    rep,
                    policy + "_over_" + control,
                    values[control],
                    values[policy],
                    past[control],
                    past[policy],
                )
        for policy in ("original", "scaled"):
            for metric in ("attainment", "answers_s"):
                a, b = (
                    lookup["ramp", p, rep, "ramp", "all"][metric] for p in ("unbounded", policy)
                )
                ref = []
                for p in ("unbounded", "token-budget"):
                    cohort = [c for c in loads if c["policy"] == p and int(c["repeat"]) in paired]
                    denom = "seconds" if metric == "answers_s" else "offered"
                    ref.append(
                        sum(int(c["cohort_slo_met"]) for c in cohort)
                        / sum(float(c[denom]) for c in cohort)
                    )
                yield ratio("admission-" + policy, rep, metric, a, b, *ref)


def decisions(ratios):
    for test, metrics, higher in [
        ("prefill-2048", ("gap_p95_ms",), False),
        ("cache-all", ("native_over_lmcache", "lmcache_over_off"), False),
        ("admission-scaled", ("attainment", "answers_s"), True),
    ]:
        signs = {}
        for rep in (*REPEATS, "pooled"):
            subset = [
                r
                for r in ratios
                if r["test"] == test and r["repeat"] == rep and r["metric"] in metrics
            ]
            require(len(subset) == len({r["metric"] for r in subset}), "Duplicate comparison")
            if len(subset) != len(metrics) or any(
                r["baseline"] is None or r["candidate"] is None for r in subset
            ):
                signs[rep] = None
            else:
                changes = [(r["candidate"] - r["baseline"]) * (1 if higher else -1) for r in subset]
                signs[rep] = 1 if min(changes) > 0 else -1 if max(changes) < 0 else 0
        yield dict(
            test=test,
            repeat0=signs[0],
            repeat1=signs[1],
            repeat2=signs[2],
            pooled=signs["pooled"],
            status=verdict(signs),
        )


def audit(run):
    root = run / "out"
    count = manifest(root)
    source = run / "source.tar.gz"
    require(
        (root / "exit-code.txt").read_text().strip() == "0"
        and (root / "source-sha256.txt").read_text().strip() == sha(source),
        "Unverified run or source",
    )
    with tarfile.open(source) as bundle:
        names = bundle.getnames()
        require(
            len(names) == len(set(names))
            and {
                "experiments/scale.json",
                "benchmarks/scale_trial.py",
                "scripts/phase26-trial.sh",
                "plans/phase26-scale.md",
            }
            <= set(names),
            "Unexpected sources",
        )
        for filename in names:
            p = Path(filename)
            require(
                p.resolve().is_relative_to(Path.cwd())
                and bundle.getmember(filename).isfile()
                and bundle.extractfile(filename).read() == p.read_bytes(),
                "Source drift",
            )
    require(
        (root / "gpu.txt").read_text().startswith("NVIDIA L40S,")
        and (root / "runtime.txt").read_text().split()[-1].split("+")[0] == "0.35.0"
        and "0.34.0" in (root / "cache-runtime.txt").read_text()
        and "0.5.9" in (root / "cache-runtime.txt").read_text(),
        "Wrong GPU or runtime",
    )
    hashes = {
        line.split()[1]: line.split()[0]
        for line in (root / "model.sha256").read_text().splitlines()
    }
    require(
        hashes == SPEC["sha256"]
        and read(root / "scale.json") == SPEC
        and sha(root / "model-config.json") == hashes["config.json"]
        and kv_bytes(read(root / "model-config.json")) == SPEC["bytes_per_token"],
        "Wrong model",
    )
    frozen = read(root / "capacity.json")
    require(frozen == layout(frozen["blocks"]), "Capacity mismatch")
    arms = [*BUDGETS, *SPEC["cache_modes"], "ramp"]
    lines = [s.split()[1:] for s in (root / "progress.txt").read_text().splitlines()]
    require(
        [k for k, v in (s for s in lines if len(s) == 2) if v == "closed"] == arms,
        "Missing or repeated engine",
    )
    require(
        [k for k, v in (s for s in lines if len(s) == 2) if v == "complete"]
        == [f"{i}-{a}" for i in REPEATS for a in order(i)],
        "Missing or repeated ramp",
    )
    offers, groups = [], []
    for arm in arms:
        if arm == "lmcache" and (root / arm / "unsupported.txt").exists():
            continue
        config = read(root / arm / "config.json")["vllm_config"]
        require(
            settings(config, arm, None if arm == "16384" else frozen) == frozen, "Changed capacity"
        )
        if arm in BUDGETS:
            rs, gs = prefill_rows(root / arm, arm, frozen["burst"])
        elif arm in SPEC["cache_modes"]:
            rs, gs = cache_rows(root, arm, frozen)
        else:
            rs, gs = ramp_rows(root, frozen)
        offers.extend(rs)
        groups.extend(gs)
    seen = set()
    outputs = {}
    for r in offers:
        key = tuple(r[k] for k in ("workload", "repeat", "group", "kind", "seq"))
        require((key, r["policy"]) not in seen, "Duplicate offer")
        seen.add((key, r["policy"]))
        if r["workload"] == "cache":
            if r["policy"] == "off":
                outputs[key] = r["output_sha256"]
            r["matches_off"] = int(outputs[key] == r["output_sha256"])
        else:
            r["matches_off"] = None
    return offers, groups, frozen, count


def plot(ratios, dest):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    values = {(r["test"], r["metric"]): r for r in ratios if r["repeat"] == "pooled"}
    fig, axes = plt.subplots(1, 3, figsize=(13.8, 4.0))
    for i, (name, title, keys, labels) in enumerate(
        [
            (
                "prefill-2048",
                "2,048 / unchunked",
                ("gap_p95_ms", "ttft_p95_ms"),
                ("Incumbent gap", "Arrival TTFT"),
            ),
            (
                "cache-all",
                "Median first token",
                ("native_over_lmcache", "lmcache_over_off"),
                ("GPU / host", "Host / full"),
            ),
            (
                "admission-scaled",
                "Token cap / unbounded",
                ("attainment", "answers_s"),
                ("Timely share", "Timely per second"),
            ),
        ]
    ):
        ax = axes[i]
        ax.axhline(1, color="#989898", ls="--", lw=1)
        ax.set_axisbelow(True)
        ax.set_title(title, weight="bold", pad=13)
        for pos, (field, label, color) in enumerate(
            [("l4_ratio", "4B · L4", "#486982"), ("ratio", "30B · L40S", "#147667")]
        ):
            data = [values[name, k][field] for k in keys]
            bars = ax.bar(
                [x + (0.18 if pos else -0.18) for x in range(2)],
                [v or 0 for v in data],
                width=0.33,
                label=label,
                color=color,
            )
            ax.bar_label(
                bars, labels=["n/a" if v is None else f"{v:.2f}×" for v in data], padding=4
            )
        ax.set_xticks([0, 1], labels)
        ax.set_ylim(0, max(1.2, ax.get_ylim()[1] * 1.18))
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="lower center", ncol=2, frameon=False)
    fig.tight_layout(rect=(0, 0.12, 1, 1))
    fig.savefig(dest / "scale.png", dpi=170)
    plt.close(fig)


def reduce(run, dest, tracking=None):
    offers, groups, frozen, count = audit(run)
    rows = list(summaries(offers))
    ratios = list(comparison(rows, groups, frozen))
    dest.mkdir(parents=True, exist_ok=True)
    write(dest / "offers.csv", [{k: v for k, v in r.items() if k != "intervals"} for r in offers])
    write(dest / "groups.csv", groups)
    write(dest / "summary.csv", rows)
    write(dest / "ratios.csv", ratios)
    write(dest / "decisions.csv", list(decisions(ratios)))
    plot(ratios, dest)
    if tracking:
        track(
            [dict(r, policy=f"{r['policy']}-{r['group']}") for r in rows], tracking, "phase26-scale"
        )
    print(
        count, "verified files,", len(offers), "requests including primes,", len(groups), "groups"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--tracking", type=Path)
    reduce(**vars(parser.parse_args()))
