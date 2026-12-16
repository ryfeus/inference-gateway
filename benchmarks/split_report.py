"""Reduce paired L4 runs, preserving both stages and every offered request."""

import argparse
import gzip
import hashlib
import json
import math
from collections import defaultdict
from itertools import pairwise
from pathlib import Path
from statistics import median

from fleet_report import write
from prefill_report import token_gaps
from prefix_cache_report import total
from pressure_cases import digest
from report import percentile
from split_cases import ARMS, GROUPS, LIMITS, SHAPES, check_rows, require


def manifest(root):
    checks = {}
    for line in (root / "SHA256SUMS").read_text().splitlines():
        sha, name = line.split("  ", 1)
        key = Path(name)
        require(
            not key.is_absolute() and ".." not in key.parts and key not in checks,
            "Invalid or repeated artifact",
        )
        path = root / key
        require(path.resolve().is_relative_to(root.resolve()), "Path escaped archive")
        require(hashlib.sha256(path.read_bytes()).hexdigest() == sha, "Checksum mismatch")
        checks[key] = sha
    require(
        set(checks)
        == {
            p.relative_to(root) for p in root.rglob("*") if p.is_file() and p != root / "SHA256SUMS"
        },
        "Incomplete file inventory",
    )
    return len(checks)


def groups(runs):
    seen = set()
    inputs = {}
    identity = {}
    for run in runs:
        hosts = [run / k / "out" for k in ("trial", "peer")]
        source = hashlib.sha256((run / "source.tar.gz").read_bytes()).hexdigest()
        for root in hosts:
            manifest(root)
            require((root / "source-sha256.txt").read_text().strip() == source, "Unmatched build")
            require("L4" in (root / "gpu.txt").read_text(), "Unexpected device")
            require(
                (root / "models.env").read_bytes() == Path("serving/models.env").read_bytes(),
                "Model revision drift",
            )
            for filename in ("version.txt", "model.sha256"):
                stamp = (root / filename).read_bytes()
                require(identity.setdefault(filename, stamp) == stamp, "Incompatible servers")
            require(identity["version.txt"].split()[0] == b"0.35.0", "Engine drift")
        for directory in sorted(p for p in hosts[0].iterdir() if p.is_dir()):
            files = list(directory.glob("*.json.gz"))
            if len(files) != len(GROUPS):
                require((hosts[0] / "exit-code.txt").read_text().strip() != "0", "Partial cell")
                print("Incomplete attempt excluded", directory.name, len(files))
                continue
            arm, rep = directory.name.split("-")
            rep = int(rep)
            require(arm in ARMS and rep in range(3) and (arm, rep) not in seen, "Duplicate cell")
            seen.add((arm, rep))
            for index, h in enumerate(hosts):
                conf = json.loads((h / directory.name / "config.json").read_bytes())["vllm_config"]
                sch = conf["scheduler_config"]
                cache = conf["cache_config"]
                require(
                    sch["max_num_seqs"] == 8
                    and sch["enable_chunked_prefill"]
                    and sch["max_num_batched_tokens"] == (512 if arm == "tuned" else 2048)
                    and sch["policy"] == ("priority" if arm == "tuned" else "fcfs")
                    and cache["enable_prefix_caching"]
                    and cache["block_size"] == 16
                    and conf["model_config"]["max_model_len"] == 18432
                    and conf["model_config"]["enforce_eager"]
                    and conf["model_config"]["dtype"] == "torch.bfloat16",
                    "Scheduler drift",
                )
                require(
                    cache["cache_dtype"] == ("fp8" if arm == "fp8" else "auto"), "Precision drift"
                )
                if arm in ("split", "fp8"):
                    cfg = conf["kv_transfer_config"]
                    require(
                        cfg["kv_role"] == ("kv_producer", "kv_consumer")[index]
                        and cfg["kv_load_failure_policy"] == "fail"
                        and cfg["kv_connector"] == "NixlConnector",
                        "Invalid KV role",
                    )
                else:
                    require(not conf.get("kv_transfer_config"), "Unexpected transfer config")
            for name in GROUPS:
                with gzip.open(directory / (name + ".json.gz")) as f:
                    g = json.load(f)
                require(
                    (g["arm"], g["repeat"], g["group"]) == (arm, rep, name), "Misidentified cell"
                )
                check_rows(name, rep, g["rows"], g["release"])
                for r in g["rows"]:
                    check_protocol(arm, r)
                    if r["kind"] in ("stream", "arrival"):
                        key = (rep, r["kind"], r["seq"] % 4)
                    elif name in ("mixed", "seeded"):
                        key = (rep, "ramp", r["seq"])
                    else:
                        key = (rep, name, r["seq"])
                    require(inputs.setdefault(key, r["sha"]) == r["sha"], "Unpaired offer")
                seconds = max(r["start_s"] + r["latency_ms"] / 1000 for r in g["rows"])
                require(math.isclose(g["seconds"], seconds) and seconds > 0, "Incorrect drain")
                yield g
    require(seen == {(a, r) for a in ARMS for r in range(3)}, "Incomplete paired matrix")


def check_protocol(arm, r):
    split = arm in ("split", "fp8")
    continued = split and r["kind"] != "letter"
    require(
        r["lane"] in (0, 1)
        and (not split or r["lane"] == 1)
        and (arm != "balanced" or r["lane"] == r["seq"] % 2),
        "Wrong destination",
    )
    require(
        r["usage"]["prompt_tokens"] == r["size"] + int(continued)
        and r["usage"]["completion_tokens"] == r["output"] - int(continued),
        "Inconsistent token accounting",
    )
    if split:
        require(0 <= r["producer_ms"] <= r["events"][0]["ms"], "Invalid producer clock")
    if continued:
        require(r["events"][0]["ids"] == [r["first"]], "Wrong first token")


def counters(g):
    def delta(lane, name, **labels):
        def count(when):
            value = total(g[when][lane], "vllm:" + name, **labels)
            require(not labels or value is not None, "Missing prompt source counter")
            return value or 0

        v = count("after") - count("before")
        require(v >= 0 and math.isfinite(v), "Invalid counter")
        return v

    split = g["arm"] in ("split", "fp8")
    n = len(g["rows"])
    expected = [n, n] if split else [sum(r["lane"] == k for r in g["rows"]) for k in range(2)]
    require(
        [delta(k, "request_success_total") for k in range(2)] == expected, "Completion mismatch"
    )
    transfers = delta(1, "nixl_bytes_transferred_count")
    payload = delta(1, "nixl_bytes_transferred_sum")
    seconds = delta(1, "nixl_xfer_time_seconds_sum")
    external = delta(1, "external_prefix_cache_hits_total")
    failed = sum(
        delta(k, name + "_total")
        for k in range(2)
        for name in (
            "nixl_num_failed_transfers",
            "nixl_num_failed_notifications",
            "nixl_num_declined_expired_reads",
            "nixl_num_kv_expired_reqs",
            "nixl_num_notifications_after_expiry",
        )
    )
    if split:
        decoder = delta(1, "prompt_tokens_by_source_total", source="local_compute")
        local = delta(1, "prompt_tokens_by_source_total", source="local_cache_hit")
        remote = delta(1, "prompt_tokens_by_source_total", source="external_kv_transfer")
        require(
            transfers == n
            and payload > 0
            and seconds > 0
            and external > 0
            and remote > 0
            and remote + local + decoder == sum(r["usage"]["prompt_tokens"] for r in g["rows"])
            and decoder <= 16 * n
            and not failed,
            "KV handoff did not reconcile",
        )
    else:
        require(not (transfers or payload or external or failed), "Unexpected transfer")
    samples = g["samples"]
    return dict(
        transfers=transfers,
        transfer_mib=payload / 2**20,
        xfer_sum_s=seconds,
        mean_xfer_ms=seconds * 1000 / n if split else None,
        external_tokens=external,
        decoder_remote_tokens=remote if split else None,
        decoder_local_hits=local if split else None,
        decoder_computed=decoder if split else None,
        failed=failed,
        prefix_hits=sum(delta(k, "prefix_cache_hits_total") for k in range(2)),
        hits_a=delta(0, "prefix_cache_hits_total"),
        hits_b=delta(1, "prefix_cache_hits_total"),
        preemptions=sum(delta(k, "num_preemptions_total") for k in range(2)),
        sample_count=len(samples),
        peak_active_a=max((s[1][0] or 0 for s in samples), default=None),
        peak_active_b=max((s[2][0] or 0 for s in samples), default=None),
        peak_waiting_a=max((s[1][1] or 0 for s in samples), default=None),
        peak_waiting_b=max((s[2][1] or 0 for s in samples), default=None),
    )


def offer(r, group, release):
    first = r["events"][0]
    gap = (
        (r["events"][1]["ms"] - first["ms"])
        if len(first["ids"]) == 1 and len(r["events"]) > 1
        else None
    )
    at = (
        release
        if r["kind"] == "arrival"
        else r["at"]
        if group in ("mixed", "seeded")
        else r["start_s"]
    )
    lag = (r["start_s"] - at) * 1000
    ttft = first["ms"] + lag
    elapsed = r["latency_ms"] + lag
    limits = LIMITS[SHAPES[r["kind"]][2]] if r["kind"] in SHAPES else None
    won = (
        int(ttft <= limits["ttft_s"] * 1000 and elapsed <= limits["completion_s"] * 1000)
        if limits
        else None
    )
    tokens = [t for e in r["events"] for t in e["ids"]]
    return dict(
        seq=r["seq"],
        kind=r["kind"],
        input_sha=r["sha"],
        output_sha=digest(tokens),
        prompt=r["size"],
        output=len(tokens),
        lane=r["lane"],
        release_s=at,
        release_lag_ms=lag,
        producer_ms=r.get("producer_ms"),
        first_ms=ttft,
        second_gap_ms=gap,
        second_ms=ttft + gap if gap is not None else None,
        elapsed_ms=elapsed,
        first_on_time=int(ttft <= 1000 * limits["ttft_s"]) if limits else None,
        completion_on_time=int(elapsed <= 1000 * limits["completion_s"]) if limits else None,
        won=won,
        correct=int(r["answer"] == r["label"]) if "label" in r else None,
        producer_first_match=int(r["first"] == tokens[0]) if "first" in r else None,
    )


def gaps(g, end):
    start = g["release"]
    for row in g["rows"]:
        if row["kind"] != "stream":
            continue
        for a, b in pairwise(row["events"]):
            if (
                len(a["ids"]) == len(b["ids"]) == 1
                and row["start_s"] + b["ms"] / 1000 > start
                and row["start_s"] + a["ms"] / 1000 < end
            ):
                yield b["ms"] - a["ms"]


def paired(rows):
    ref = {(r["repeat"], r["group"], r["seq"]): r for r in rows if r["arm"] == "balanced"}
    for r in rows:
        b = ref[r["repeat"], r["group"], r["seq"]]
        r["changed"] = int(r["output_sha"] != b["output_sha"])


def delivery(rows, seconds):
    wins = [r for r in rows if r["won"]]
    return dict(
        offered=len(rows),
        first_on_time=sum(r["first_on_time"] for r in rows),
        completion_on_time=sum(r["completion_on_time"] for r in rows),
        wins=len(wins),
        attainment=len(wins) / len(rows),
        useful_tps=sum(r["output"] for r in wins) / seconds,
        wins_s=len(wins) / seconds,
        compute_usd_per_win=2 * 0.9776 * seconds / 3600 / len(wins) if wins else None,
    )


def evaluate(g, rows, duration):
    group = g["group"]
    summary = dict(seconds=g["seconds"], offered=len(rows), **counters(g))
    measured = rows
    window = []
    if group in ("burst", "quiet", "primed"):
        active = [r for r in g["rows"] if r["kind"] == "stream"]
        end = g["release"] + duration
        summary.update(token_gaps(active, g["release"], end))
        window = list(gaps(g, end))
        summary["active_at_end"] = sum(r["start_s"] + r["latency_ms"] / 1000 >= end for r in active)
        if group != "quiet":
            measured = [r for r in rows if r["kind"] == "arrival"]
            # Diagnostic only. The registered window ends with token one.
            if all(r["second_ms"] is not None for r in measured):
                second_end = g["release"] + max(r["second_ms"] for r in measured) / 1000
                through_second = token_gaps(active, g["release"], second_end)
                summary["active_at_second"] = sum(
                    r["start_s"] + r["latency_ms"] / 1000 >= second_end for r in active
                )
                summary["p95_through_second_ms"] = through_second["p95_ms"]
                summary["max_through_second_ms"] = through_second["max_gap_ms"]
    if group in ("mixed", "seeded"):
        summary.update(delivery(rows, g["seconds"]))
    if group == "quality":
        summary.update(correct=sum(r["correct"] for r in rows))
    for field in ("first_ms", "second_gap_ms", "second_ms", "elapsed_ms"):
        v = [r[field] for r in measured if r[field] is not None]
        summary["p95_" + field] = percentile(v, 0.95)
        summary["max_" + field] = max(v, default=None)
    return summary, window


def acceptance(runs, offers, windows, arms=ARMS):
    def select(arm, group):
        return [r for r in runs if r["arm"] == arm and r["group"] == group]

    def central(arm, g, k):
        return median(r[k] for r in select(arm, g))

    summary = []
    for arm in arms:
        mix = select(arm, "mixed")
        label = select(arm, "quality")
        arrivals = [
            r
            for r in offers
            if r["arm"] == arm and r["group"] == "burst" and r["kind"] == "arrival"
        ]
        summary.append(
            dict(
                arm=arm,
                median_p95_ms=central(arm, "burst", "p95_ms"),
                pooled_p95_ms=percentile(windows[arm, "burst"], 0.95),
                median_ttft_ms=central(arm, "burst", "p95_first_ms"),
                pooled_ttft_ms=percentile([r["first_ms"] for r in arrivals], 0.95),
                median_gap12_ms=central(arm, "burst", "p95_second_gap_ms"),
                median_arrival_e2e_ms=central(arm, "burst", "p95_elapsed_ms"),
                mixed_wins=sum(r["wins"] for r in mix),
                mixed_offers=sum(r["offered"] for r in mix),
                mixed_useful_tps=central(arm, "mixed", "useful_tps"),
                correct=sum(r["correct"] for r in label),
                labeled=sum(r["offered"] for r in label),
            )
        )
    baseline = max(
        (r for r in summary if r["arm"] in ("balanced", "tuned")),
        key=lambda r: (r["mixed_wins"], r["mixed_useful_tps"], -r["median_p95_ms"]),
    )
    for row in summary:
        if row["arm"] not in ("split", "fp8"):
            row["role"] = "control" if row == baseline else "alternate"
            continue
        row["role"] = "test"
        row["gap_reduction"] = 1 - row["median_p95_ms"] / baseline["median_p95_ms"]
        row["first_increase"] = row["median_ttft_ms"] / baseline["median_ttft_ms"] - 1
        row["useful_ratio"] = row["mixed_useful_tps"] / baseline["mixed_useful_tps"]
        row["quality_loss_pp"] = 100 * (
            baseline["correct"] / baseline["labeled"] - row["correct"] / row["labeled"]
        )
        row["passed"] = int(
            row["gap_reduction"] >= 0.5
            and row["first_increase"] <= 0.2
            and row["useful_ratio"] >= 0.9
            and row["quality_loss_pp"] <= 1
        )
    return summary


def reduce_trials(runs, dest):
    rows, offers, classes = [], [], []
    windows = defaultdict(list)
    batches = defaultdict(dict)
    for g in groups(runs):
        batches[g["arm"], g["repeat"]][g["group"]] = g
    for (arm, rep), batch in sorted(batches.items()):
        for name in GROUPS:
            g = batch[name]
            idents = dict(arm=arm, repeat=rep, group=name)
            cohort = [{**idents, **offer(r, name, g["release"])} for r in g["rows"]]
            offers.extend(cohort)
            ref = batch["burst"] if name == "quiet" else g
            duration = max(
                (
                    r["start_s"] + r["events"][0]["ms"] / 1000 - ref["release"]
                    for r in ref["rows"]
                    if r["kind"] == "arrival"
                ),
                default=0,
            )
            stats, window = evaluate(g, cohort, duration)
            windows[arm, name].extend(window)
            rows.append({**idents, **stats})
            if name in ("mixed", "seeded"):
                for kind in SHAPES:
                    subset = [r for r in cohort if r["kind"] == kind]
                    classes.append(dict(**idents, kind=kind, **delivery(subset, g["seconds"])))
    paired(offers)
    summary = acceptance(rows, offers, windows)
    dest.mkdir(exist_ok=True, parents=True)
    for name, table in (
        ("runs", rows),
        ("offers", offers),
        ("classes", classes),
        ("acceptance", summary),
    ):
        cols = dict.fromkeys(k for r in table for k in r)
        write(dest / (name + ".csv"), [cols | r for r in table])
    print("Verified", len(rows), "groups", len(offers), "offers")
    for r in summary:
        print(r)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    reduce_trials(args.runs, args.dest)
