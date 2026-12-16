"""Validate paired Phase 17B inputs, decisions, engine work and frozen forecasts."""

import argparse
import csv
import json
import math
import tarfile
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from statistics import mean

from fleet_calibration import rows, sha
from fleet_report import write
from prefix_cache_report import total
from pressure_cases import digest
from pressure_report import iterations
from replication_cases import FREEZE, POLICIES, SLOTS, Router, inputs, prepare
from report import percentile
from route_cases import require
from route_report import read, reduce_verified, verify_cell
from split_report import manifest

FROZEN = json.loads(FREEZE.read_text())
TOKENIZER = "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"
ROLES = ("trial", "peer")
MATRIX = {f"{arm}-{i}" for arm in (*SLOTS, "tight", "spare") for i in range(3)}


def restore(runs):
    cells = {}
    identity = {}
    for run in runs:
        source = run / "source.tar.gz"
        with tarfile.open(source) as archive:
            for relative in (
                FREEZE,
                Path("benchmarks/replication_cases.py"),
                Path("benchmarks/replication_trial.py"),
                Path("benchmarks/replication_forecast.py"),
                Path("benchmarks/residency_pool.py"),
                Path("benchmarks/route_trial.py"),
                Path("benchmarks/route_cases.py"),
                Path("experiments/overload.json"),
            ):
                require(
                    archive.extractfile(str(relative)).read() == relative.read_bytes(),
                    "Changed source or predictions",
                )
        hosts = [run / role / "out" for role in ROLES]
        for host in hosts:
            manifest(host)
            require(
                (host / "source-sha256.txt").read_text().strip() == sha(source), "Unmatched build"
            )
            require(
                (host / "models.env").read_bytes() == Path("serving/models.env").read_bytes(),
                "Wrong checkpoint",
            )
            for f in ("model.sha256", "version.txt"):
                data = (host / f).read_text()
                require(identity.setdefault(f, data) == data, "Replica mismatch")
            require(
                identity["version.txt"].split()[0] == "0.35.0"
                and identity["model.sha256"].split()[0] == TOKENIZER
                and "NVIDIA L4" in (host / "gpu.txt").read_text(),
                "Unexpected runtime",
            )
        failed = any((d / "exit-code.txt").read_text().strip() != "0" for d in hosts)
        for tag in sorted({p.name for h in hosts for p in h.iterdir() if p.is_dir()}):
            require(tag in MATRIX and tag not in cells, "Unknown or duplicate cell")
            pair = [h / tag for h in hosts]
            expected = 7 if tag.split("-")[0] in SLOTS else 25
            if len(list(pair[0].glob("*.json.gz"))) != expected or not all(
                (d / "engine.log").exists() for d in pair
            ):
                require(failed, "Incomplete cell")
                continue
            cells[tag] = pair
    require(set(cells) == MATRIX, "Incomplete paired matrix")
    return cells


def verify_dispatch(data, offers, prompts, policy, slots):
    """Replay the recorded completion order, without using engine hit data in routing."""
    router = Router(policy, slots * 1024, FROZEN["costs"])
    indexed = {r["seq"]: r for r in data["rows"]}
    require(len(indexed) == len(data["rows"]), "Duplicate row")
    issued = {}
    cursor = 0
    clock = 0
    for event, seq in data["sequence"]:
        require(seq in indexed, "Missing request")
        row = indexed[seq]
        if event == "offer":
            require(cursor < len(offers) and offers[cursor].seq == seq, "Unexpected release")
            require(row["dispatch"] >= max(clock, offers[cursor].at), "Early dispatch")
            clock = row["dispatch"]
            for item, lane, estimates in router.place(offers[cursor], clock):
                r = indexed[item.seq]
                ids, label = prompts[item.seq]
                require(
                    all(r[k] == v for k, v in asdict(item).items())
                    and r["lane"] == lane
                    and r["dispatch"] == clock
                    and r["estimates"] == estimates,
                    "Placement drift",
                )
                require(
                    r["sha"] == digest(ids) and r["label"] == label and len(ids) == item.tokens,
                    "Prompt mismatch",
                )
                issued[item.seq] = item
            cursor += 1
        else:
            require(
                event == "end"
                and seq in issued
                and row["dispatch"] <= row["start"]
                and row["finish"] >= clock
                and row["finish"] > row["start"]
                and math.isfinite(row["finish"]),
                "Bad completion event",
            )
            clock = row["finish"]
            router.finish(issued[seq], row["lane"], row["response"]["ok"])
    require(
        not any(router.pending) and cursor == len(offers) and set(issued) == set(indexed),
        "Incomplete or uncharged work",
    )
    return issued


def score(item, row, tokenizer):
    response = row["response"]
    observed = dict(
        seq=item.seq,
        kind=item.kind,
        phase=item.phase,
        lane=row["lane"],
        at=item.at,
        finish=row["finish"],
        lag=row["start"] - item.at,
        service=row["finish"] - row["start"],
        key=item.key,
        dispatch=row["dispatch"],
        predicted=row["estimates"][row["lane"]]["warm"],
        prompt=item.tokens,
        ok=int(response["ok"]),
        valid=0,
        won=0,
        first_on_time=0,
        finish_on_time=0,
        hit=0,
        full=0,
        output=0,
        ttft=None,
        gaps=[],
    )
    if not response["ok"]:
        return observed
    ids = []
    times = []
    for event in response["events"]:
        require(len(event["ids"]) == 1, "Coalesced token timing")
        ids.extend(event["ids"])
        times.extend([event["ms"]] * len(event["ids"]))
    usage = response["usage"]
    hit = usage["prompt_tokens_details"]["cached_tokens"]
    require(
        usage["prompt_tokens"] == item.tokens
        and 0 <= hit < item.tokens
        and hit % 64 == 0
        and usage["completion_tokens"] == len(ids) == item.outputs
        and times == sorted(times)
        and 0 < times[0] <= times[-1] <= observed["service"] + 0.01,
        "Bad token stream or clock",
    )
    first = tokenizer.decode(ids[:1]).strip()
    require(row["first"] == first, "Wrong first token")
    valid = row["label"] is None or row["label"] == first
    ttft = observed["lag"] + times[0]
    limit, due = item.limits
    won = item.seq >= 0 and valid and ttft <= limit and row["finish"] - item.at <= due
    return dict(
        observed,
        valid=int(valid),
        won=int(won),
        first_on_time=int(ttft <= limit),
        finish_on_time=int(row["finish"] - item.at <= due),
        hit=hit,
        output=len(ids),
        full=int(item.prefix > 0 and hit >= item.prefix),
        ttft=ttft,
        gaps=[b - a for a, b in pairwise(times)],
    )


def reconcile(before, after, items):
    def diff(metric, **labels):
        a, b = (total(t, "vllm:" + metric, **labels) for t in (before, after))
        require(a is not None and b is not None and b >= a, "Invalid counter " + metric)
        return b - a

    done = [r for r in items if r["ok"]]
    outputs = sum(r["output"] for r in done)
    prompt = sum(r["prompt"] for r in done)
    hits = sum(r["hit"] for r in done)
    computed = diff("request_prefill_kv_computed_tokens_sum")

    def source(value):
        return diff("prompt_tokens_by_source_total", source=value)

    preempted = diff("num_preemptions_total")
    require(
        diff("request_success_total") == len(done)
        and diff("request_generation_tokens_sum") == outputs
        and source("external_kv_transfer") == 0
        and source("local_cache_hit") == hits
        and source("local_compute") == prompt - hits,
        "Worker source mismatch",
    )
    require(
        computed >= prompt - hits
        and diff("generation_tokens_total") >= outputs
        and diff("prefix_cache_hits_total") >= hits,
        "Dropped work",
    )
    if not preempted:
        require(
            computed == prompt - hits
            and diff("prefix_cache_hits_total") == hits
            and diff("generation_tokens_total") == outputs,
            "Unexpected prompt or decode work",
        )
    return dict(
        completed=len(done),
        prompt=prompt,
        local=hits,
        computed=int(computed),
        output=outputs,
        preemptions=int(preempted),
        queue_ms=1000 * diff("request_queue_time_seconds_sum"),
        extra=int(computed - prompt + hits),
    )


def summarize(group, seconds):
    first = [r["ttft"] for r in group if r["ttft"] is not None]
    gaps = [g for r in group for g in r["gaps"]]
    wins = sum(r["won"] for r in group)
    return dict(
        offers=len(group),
        completed=sum(r["ok"] for r in group),
        valid=sum(r["valid"] for r in group),
        first_on_time=sum(r["first_on_time"] for r in group),
        finish_on_time=sum(r["finish_on_time"] for r in group),
        wins=wins,
        fraction=wins / len(group),
        rate=wins / seconds,
        seconds=seconds,
        ttft50_ms=percentile(first, 0.5),
        ttft95_ms=percentile(first, 0.95),
        gap50_ms=percentile(gaps, 0.5),
        gap95_ms=percentile(gaps, 0.95),
        prompt=sum(r["prompt"] for r in group),
        cached=sum(r["hit"] for r in group),
        output=sum(r["output"] for r in group),
        service_s=sum(r["service"] for r in group) / 1000,
        internal_computed=sum(r.get("internal_computed", 0) for r in group),
        predicted_full=sum(r["predicted"] for r in group),
        full=sum(r["full"] for r in group),
        false_warm=sum(r["predicted"] and not r["full"] for r in group),
        false_cold=sum(not r["predicted"] and r["full"] for r in group),
        lag95_ms=percentile([r["lag"] for r in group], 0.95),
    )


def engine_check(folder, arm):
    conf = json.loads((folder / "config.json").read_text())["vllm_config"]
    cache = conf["cache_config"]
    slots = SLOTS[arm]
    require(
        cache["cache_dtype"] == "auto"
        and cache["enable_prefix_caching"]
        and cache["block_size"] == 64
        and cache["kv_cache_memory_bytes"] == (slots * 1024 + 128) * 147456
        and cache["num_gpu_blocks"] == slots * 16 + 2
        and conf["model_config"]["dtype"] == "torch.bfloat16"
        and conf["model_config"]["max_model_len"] == (16640 if arm == "public" else 8448)
        and conf["model_config"]["enforce_eager"]
        and conf["scheduler_config"]["max_num_seqs"] == 8
        and conf["scheduler_config"]["max_num_batched_tokens"] == 2048
        and conf["scheduler_config"]["enable_chunked_prefill"]
        and not conf.get("kv_transfer_config"),
        "Incompatible replicas",
    )
    records = [json.loads(s) for s in (folder / "pool.jsonl").read_text().splitlines()]
    require(
        len(records) == 7
        and all(
            r["blocks"] == slots * 16 + 2
            and r["free_before"] == r["free_after"] == r["blocks"] - 1
            and r["held"] == 0
            and not r["target"]["protect"]
            for r in records
        ),
        "Pool reset or coverage error",
    )
    return records


def samples(folder):
    with (folder / "device.csv").open() as f:
        records = csv.reader(f)
        next(records)
        for stamp, mib, pct in records:
            t = datetime.strptime(stamp, "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=UTC)
            yield t.timestamp(), int(mib), int(pct)


def schedule(folder, work):
    log = (folder / "engine.log").read_text()
    steps = iterations(log)
    boundaries = []
    count = 0
    for line in log.splitlines():
        if "Iteration(" in line:
            count += 1
        if "Successfully reset prefix cache" in line:
            boundaries.append(count)
    require(
        steps
        and steps[0] == (0, 1, 1056, 0, 0)
        and len(boundaries) == len(work) + 1
        and boundaries[0] in (0, 1)
        and all(0 < s[1] + s[3] <= 8 and 0 < s[2] + s[4] <= 2048 for s in steps),
        "Invalid iteration or reset",
    )
    # A drained reset can precede the last two logger entries. Recover each
    # boundary from independent per-policy usage and check against the log.
    cursor = 1
    for i, r in enumerate(work):
        start = cursor
        prefill = r["computed"]
        decode = r["output"] - r["completed"]
        while cursor < len(steps) and prefill + decode > 0:
            step = steps[cursor]
            prefill -= step[2]
            decode -= step[4]
            cursor += 1
        last = i == len(work) - 1
        require(
            prefill == 0
            and 0 <= decode <= (2 * 8 if last else 0)
            and abs(cursor - boundaries[i + 1]) <= 2,
            f"Schedule {r['policy']}: {prefill} context, {decode} decode, "
            f"reset delta {cursor - boundaries[i + 1]}",
        )
        r.update(
            iterations=cursor - start,
            reset_delta=cursor - boundaries[i + 1],
            max_batch=max((s[1] + s[3] for s in steps[start:cursor]), default=0),
            missing_tokens=decode,
        )
    require(cursor == len(steps), "Unaccounted scheduler work")
    return dict(
        iterations=len(steps),
        max_batch=max(s[1] + s[3] for s in steps),
        context=sum(s[2] for s in steps),
        decode=sum(s[4] for s in steps),
        expected_context=1056 + sum(r["computed"] for r in work),
        expected_decode=sum(r["output"] - r["completed"] for r in work),
        missing_tokens=work[-1]["missing_tokens"],
    )


def copy_work(group, copies):
    def later(r):
        return any(
            c["ok"]
            and r["key"] == c["key"]
            and r["lane"] == c["lane"]
            and r["dispatch"] >= c["finish"]
            for c in copies
        )

    reuse = [r for r in group if later(r)]
    return dict(
        copies=len(copies),
        copy_ok=sum(c["ok"] for c in copies),
        copy_prompt=sum(c["prompt"] for c in copies),
        copy_hits=sum(c["hit"] for c in copies),
        copy_output=sum(c["output"] for c in copies),
        copy_service_ms=sum(c["service"] for c in copies),
        later_on_target=len(reuse),
        later_full=sum(r["full"] for r in reuse),
    )


def recovery(items):
    cutoff = min((r["at"] for r in items if r["phase"] == "recovery"), default=None)
    early = [r for r in items if r["at"] < cutoff] if cutoff is not None else []
    return dict(
        pending_peak=max(
            sum(r["dispatch"] <= x["dispatch"] < r["finish"] for r in items) for x in items
        ),
        pending_at_recovery=sum(r["finish"] > cutoff for r in early) if early else None,
        drain_ms=max(0, max(r["finish"] for r in early) - cutoff) if early else None,
    )


def compare(values):
    for arm in SLOTS:
        passed = 0
        comparisons = []
        for rep in range(3):

            def get(policy, arm=arm, rep=rep):
                return values[arm, rep, policy]

            c = get("copy")
            result = dict(arm=arm, repeat=rep)
            win = True
            for policy in ("home", "predicted"):
                b = get(policy)
                require(c["offers"] == b["offers"], "Unpaired arrival count")
                for metric in ("wins", "rate", "evictions", "computed", "ttft95_ms"):
                    result[f"{metric}_vs_{policy}"] = (
                        c[metric] - b[metric] if None not in (c[metric], b[metric]) else None
                    )
                win &= c["wins"] > b["wins"] and c["rate"] > b["rate"]
            passed += win
            comparisons.append(dict(**result, passed=int(win)))
        for result in comparisons:
            yield dict(**result, repeats_passed=passed, accepted=int(passed >= 2))


def errors(pred, offers, wins, rate):
    require(pred["offers"] == offers, "Forecast size mismatch")
    return dict(
        offers=offers,
        wins=wins,
        forecast_wins=pred["wins"],
        error_pp=100 * (pred["wins"] - wins) / offers,
        rate=rate,
        forecast_rate=pred["rate"],
        error_per_s=pred["rate"] - rate,
    )


def main_cell(tag, pair, tokenizer, window, devices):
    arm, rep = tag.split("-")
    rep = int(rep)
    pools = [engine_check(folder, arm) for folder in pair]
    offers, prompts = prepare(
        arm, rep, lambda s: tokenizer.encode(s, add_special_tokens=False).ids, window
    )
    require(inputs(offers, prompts) == FROZEN["inputs"][tag], "Changed trial inputs")
    work = [[], []]
    end = 0
    for order, policy in enumerate(POLICIES[rep:] + POLICIES[:rep]):
        data = read(pair[0] / f"{policy}.json.gz")
        require(
            data["arm"] == arm
            and data["policy"] == policy
            and data["epoch"] > end
            and len(data["before"]) == len(data["after"]) == 2,
            "Policy order mismatch",
        )
        issued = verify_dispatch(data, offers, prompts, policy, SLOTS[arm])
        all_items = [score(issued[row["seq"]], row, tokenizer) for row in data["rows"]]
        seconds = max(r["finish"] for r in all_items) / 1000
        end = data["epoch"] + seconds
        logical = [r for r in all_items if r["seq"] >= 0]
        copies = [r for r in all_items if r["seq"] < 0]
        costs = {-1 - c["seq"]: c["prompt"] - c["hit"] for c in copies if c["ok"]}
        for r in logical:
            r["internal_computed"] = costs.get(r["seq"], 0)
        ids = dict(arm=arm, repeat=rep, policy=policy)
        for h in range(2):
            items = [r for r in all_items if r["lane"] == h]
            usage = reconcile(data["before"][h], data["after"][h], items)
            gpu = [s for s in devices[h] if data["epoch"] <= s[0] <= end]
            require(not devices[h] or len(gpu) >= int(seconds * 0.8), "Missing GPU samples")
            work[h].append(
                dict(
                    **ids,
                    lane=h,
                    logical=sum(r["seq"] >= 0 for r in items),
                    calls=len(items),
                    **usage,
                    evictions=pools[h][order]["evicted"],
                    gpu_samples=len(gpu),
                    memory_mib=max((s[1] for s in gpu), default=None),
                    util_pct=mean(s[2] for s in gpu) if gpu else None,
                )
            )
        latest = [lane[-1] for lane in work]
        totals = {
            k: sum(r[k] for r in latest)
            for k in ("evictions", "computed", "preemptions", "queue_ms")
        }
        summary = dict(
            **ids,
            **summarize(logical, seconds),
            **copy_work(logical, copies),
            **totals,
            **recovery(all_items),
            all_dispatched_before_first_finish=int(
                max(r["dispatch"] for r in logical) < min(r["finish"] for r in all_items)
            ),
            imbalance=abs(latest[0]["logical"] - latest[1]["logical"]) / len(logical),
        )
        yield "groups", summary
        yield "logical", (arm, rep, policy, seconds, logical)
        pred = FROZEN["predictions"][tag][policy]
        yield (
            "errors",
            dict(
                **ids,
                **errors(pred, len(logical), summary["wins"], summary["rate"]),
                ttft95_ms=summary["ttft95_ms"],
                forecast_ttft95_ms=pred["ttft95_ms"],
                error_ms=pred["ttft95_ms"] - summary["ttft95_ms"]
                if summary["ttft95_ms"] is not None
                else None,
                copies=len(copies),
                forecast_copies=pred["copies"],
            ),
        )
    for h, folder in enumerate(pair):
        yield "schedules", dict(arm=arm, repeat=rep, lane=h, **schedule(folder, work[h]))
        for row in work[h]:
            yield "replicas", row


def breakdown(trials):
    # Each class uses the common duration of the whole policy run, including copies.
    elapsed = defaultdict(float)
    members = defaultdict(list)
    for arm, rep, policy, seconds, logical in trials:
        for index in (rep, "pooled"):
            for field in ("all", "kind", "phase"):
                for value in sorted({r.get(field, "all") for r in logical}):
                    key = arm, index, policy, field, value
                    elapsed[key] += seconds
                    members[key].extend(r for r in logical if r.get(field, "all") == value)
    for key, group in members.items():
        arm, index, policy, field, value = key
        yield dict(
            arm=arm,
            repeat=index,
            policy=policy,
            by=field,
            value=value,
            **summarize(group, elapsed[key]),
        )


def controls(cells, dest):
    verified = []
    for tag, pair in cells.items():
        arm, rep = tag.split("-")
        if arm not in SLOTS:
            slots, steps = verify_cell(pair, arm)
            verified.append((pair[0], arm, int(rep), slots, steps))
    reduce_verified(verified, dest, export_offers=False)
    forecasts = []
    for r in rows(dest / "groups.csv"):
        keys = {k: r[k] for k in ("arm", "repeat", "order", "policy", "shock")}
        name = "{arm}-{repeat}/{order}-{policy}-{shock}".format(**keys)
        forecasts.append(
            dict(
                **keys,
                **errors(
                    FROZEN["controls"][name],
                    int(r["offered"]),
                    int(r["wins"]),
                    float(r["useful_s"]),
                ),
            )
        )
    require(len(forecasts) == len(FROZEN["controls"]) == 144, "Incomplete interventions")
    write(dest / "errors.csv", forecasts)


def reduce_trials(runs, tokenizer, window, dest):
    from tokenizers import Tokenizer

    require(sha(tokenizer) == TOKENIZER, "Wrong tokenizer")
    require(
        digest(window) == "76cb97be6ba3245ed35231fc98ec85eec567144a2be6208634087ccb1a0f1495",
        "Wrong window",
    )
    tok = Tokenizer.from_file(str(tokenizer))
    cells = restore(runs)
    devices = {}
    tables = defaultdict(list)
    for tag, pair in sorted(cells.items()):
        if tag.split("-")[0] not in SLOTS:
            continue
        for path in pair:
            if path.parent not in devices:
                devices[path.parent] = list(samples(path.parent))
                require(devices[path.parent], "No GPU readings")
        for table, row in main_cell(tag, pair, tok, window, [devices[p.parent] for p in pair]):
            tables[table].append(row)
        print("Verified", tag)
    logical = tables.pop("logical")
    tables["breakdown"] = list(breakdown(logical))
    lanes = {
        (arm, rep, policy): {r["seq"]: r["lane"] for r in items}
        for arm, rep, policy, _, items in logical
    }
    for group in tables["groups"]:
        arm, rep = group["arm"], group["repeat"]
        actual = lanes[arm, rep, group["policy"]]
        reference = lanes[arm, rep, "predicted"]
        require(actual.keys() == reference.keys(), "Unpaired offers")
        group["changed_from_predicted"] = sum(actual[i] != reference[i] for i in actual)
    tables["comparisons"] = list(
        compare({(r["arm"], r["repeat"], r["policy"]): r for r in tables["groups"]})
    )
    controls(cells, dest / "controls")
    for table, records in tables.items():
        write(dest / (table + ".csv"), records)
    print("Verified", sum(r["offers"] for r in tables["groups"]), "batched offers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer", required=True, type=Path)
    parser.add_argument("--window", required=True, type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    reduce_trials(args.runs, args.tokenizer, json.loads(args.window.read_text()), args.dest)
