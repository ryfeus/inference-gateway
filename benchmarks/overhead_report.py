"""Audit isolated proxy traces and compute paired differences before taking percentiles."""

import argparse
import tarfile
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

from fleet_calibration import sha
from fleet_report import write
from overhead_cases import LIMITS, PATHS, cases, digest, require, route
from prefix_cache_report import total
from pressure_report import iterations
from replication_report import ROLES, TOKENIZER, reconcile
from report import percentile
from route_report import read
from split_report import manifest
from tier_report import engine

Q = (50, 95, 99)


def quant(rows, k):
    values = [r[k] for r in rows if r[k] is not None]
    return {f"{k}_p{q}": percentile(values, q / 100) for q in Q}


def audit_trace(case, data, jobs):
    trace = data["trace"]
    if case.path == "direct":
        require(not trace, "Unexpected gateway")
        return {}
    records = trace["records"]
    gate = trace["gate"]
    require(
        set(records) == {j["key"] for j in jobs}
        and gate["completed"] == len(jobs)
        and trace["loads"] == [0, 0]
        and not gate["active"]
        and not gate["waiting"]
        and trace["cpu_ms"] > 0
        and Counter(v["outcome"] for v in records.values()) == gate["outcomes"],
        "Missing records or leaked gate",
    )
    events = []
    for j in jobs:
        key = j["key"]
        r = records[key]
        require(r["entered"] <= r["queued"] <= r["closed"], "Invalid ingress")
        if "submitted" not in r:
            require(not case.forced and r["outcome"] in ("full", "queue_timeout"), "Missing POST")
            continue
        require(
            r["queued"]
            <= r["acquired"]
            <= r["submitted"]
            <= r["headers"]
            <= r["data"]
            <= r["released"]
            <= r["closed"],
            "Invalid proxy clock",
        )
        events.extend([(r["submitted"], 1, j["seq"]), (r["released"], -1, j["seq"])])
    load = [0, 0]
    for _, change, i in sorted(events):
        j = jobs[i]
        record = records[j["key"]]
        if change == 1:
            require(record["load"] == load, "Outstanding load drift")
            lane = j["home"]
            if case.path in ("track", "route"):
                locations = [] if j["prime"] is None else [j["prime"]]
                require(record["locations"] == locations, "Prefix index drift")
                if case.path == "route":
                    suggested = route(lane, load, locations)
                    require(record["suggested"] == suggested, "Decision drift")
                    if not case.forced:
                        lane = suggested
            require(lane == record["lane"], "Unmatched backend")
        load[record["lane"]] += change
        require(
            min(load) >= 0 and (case.path == "forward" or sum(load) <= (24 if case.forced else 8)),
            "Capacity exceeded",
        )
    require(load == [0, 0], "Unreleased backend")
    return records


def score(case, data, live):
    require(data["case"] == vars(case) and data["live"] == live, "Mislabeled group")
    jobs = list(case.jobs())
    records = audit_trace(case, data, jobs)
    wave = None
    last = data["start"]
    for j, row in zip(jobs, data["rows"], strict=True):
        require(j["key"] == row["key"] and row["sha"] == digest(j["prompt"]), "Unmatched request")
        at = row["at"]
        if case.mode == "active":
            require(at == data["start"] + j["at"] / 1000, "Shifted offer")
        elif j["seq"] % case.width == 0:
            require(at >= last, "Overlapping waves")
            wave = at
        else:
            require(at == wave, "Split wave")
        last = max(last, row["finish"])
        status = row["status"]
        meta = records.get(j["key"], {})
        success = status == 200 and row["done"]
        cancel = case.mode == "cancel"
        expected = (
            "cancelled" if cancel else {200: "200", 429: "full", 504: "queue_timeout"}[status]
        )
        require(not meta or meta["outcome"] == expected, "Status disagreement")
        sent = status == 200
        require(
            (case.mode == "active" or sent)
            and (success or not row["done"])
            and (not sent or (cancel != success)),
            "Broken completion",
        )
        lane = meta.get("lane", j["home"] if not meta else None)
        require((lane is not None) == sent, "Unaccounted submission")
        events = row["events"]
        times = [t for t, ids in events for _ in ids]
        require(
            at <= row["start"] <= row["finish"] <= data["observed_end"]
            and times == sorted(times)
            and all(row["start"] <= t <= row["finish"] for t in times)
            and (len(times) == case.output if success else len(times) == int(cancel)),
            "Stream accounting",
        )
        hit = None
        if success:
            usage = row["usage"]
            require(
                usage["completion_tokens"] == case.output
                and usage["prompt_tokens"] == len(j["prompt"]),
                "Usage mismatch",
            )
            if live:
                hit = usage["prompt_tokens_details"]["cached_tokens"]
                require(
                    hit == (len(j["prompt"]) - 16 if lane == j["prime"] else 0), "Unexpected hit"
                )
        if not live and times:
            require(all(n == 73 for _, ids in events for n in ids), "Fixed body drift")
        first = times[0] - at if times else None
        e2e = row["finish"] - at
        limit = LIMITS[j["kind"]]
        won = success and first <= limit["ttft_s"] and e2e <= limit["completion_s"]
        forwarded = meta and "submitted" in meta
        yield dict(
            seq=j["seq"],
            kind=j["kind"],
            status=status,
            submitted=int(sent),
            ok=int(success),
            won=int(won),
            disconnected=int(cancel),
            lane=lane,
            home=j["home"],
            moved=int(sent and lane != j["home"]),
            prompt=len(j["prompt"]) if sent else 0,
            hit=hit,
            output=len(times),
            ttft=1000 * first if first is not None else None,
            e2e=e2e * 1000 if success else None,
            disposition=e2e * 1000,
            queue=1000 * (meta["acquired"] - meta["queued"]) if forwarded else None,
            prepare=1000 * (meta["queued"] - meta["entered"] + meta["submitted"] - meta["acquired"])
            if forwarded
            else None,
            backend=1000 * (meta["data"] - meta["submitted"]) if forwarded else None,
            cleanup=1000 * (meta["closed"] - row["finish"]) if meta and cancel else None,
            send_lag=1000 * (row["start"] - at),
            gaps=[1000 * (b - a) for a, b in pairwise(times)],
            signature=digest([n for _, ids in events for n in ids]),
        )


def paired(arm, base):
    require(
        arm["seq"] == base["seq"]
        and arm["lane"] == base["lane"]
        and arm["hit"] == base["hit"]
        and arm["ok"]
        and base["ok"],
        "Mispaired outcomes",
    )
    return dict(
        ttft=arm["ttft"] - base["ttft"],
        e2e=arm["e2e"] - base["e2e"],
        agree=int(arm["signature"] == base["signature"]),
    )


def first_token_ranks(rows, width):
    """Rank client-observed token one inside the same wave and replica. Keep ties."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["seq"] // width, row["lane"]].append(row)
    return {
        row["seq"]: 1 + sum(other["ttft"] < row["ttft"] for other in group)
        for group in groups.values()
        for row in group
    }


def pair_tables(index):
    pool = defaultdict(list)
    for (env, mode, width, rep, path), rows in sorted(index.items()):
        if path == "direct" or mode not in ("warm", "cold"):
            continue
        ranks = first_token_ranks(rows, width)
        for control in dict.fromkeys(("direct", PATHS[PATHS.index(path) - 1])):
            baseline = index[env, mode, width, rep, control]
            previous = first_token_ranks(baseline, width)
            for x, y in zip(rows, baseline, strict=True):
                v = paired(x, y)
                yield (
                    "pairs",
                    dict(
                        environment=env,
                        mode=mode,
                        width=width,
                        rep=rep,
                        path=path,
                        control=control,
                        seq=x["seq"],
                        rank=ranks[x["seq"]],
                        control_rank=previous[y["seq"]],
                        **v,
                    ),
                )
                pool[env, mode, width, path, control, rep].append(v)
                pool[env, mode, width, path, control, "pooled"].append(v)
    for (env, mode, width, path, control, rep), rows in pool.items():
        require(len(rows) == (144 if rep == "pooled" else 48), "Incomplete pairs")
        record = dict(
            environment=env,
            mode=mode,
            width=width,
            rep=rep,
            path=path,
            control=control,
            pairs=len(rows),
            agree=sum(r["agree"] for r in rows),
            **quant(rows, "ttft"),
            **quant(rows, "e2e"),
        )
        for q in Q:
            passed = sum(
                abs(
                    percentile(
                        [r["ttft"] for r in pool[env, mode, width, path, control, i]], q / 100
                    )
                )
                <= 5
                for i in range(3)
            )
            record[f"repeats_p{q}"] = passed
            record[f"within_p{q}"] = (
                int(passed >= 2 and abs(record[f"ttft_p{q}"]) <= 5) if rep == "pooled" else None
            )
        yield "added", record


def summary(rows, seconds):
    successes = [r for r in rows if r["ok"]]
    gaps = [t for r in rows for t in r["gaps"]]
    wins = sum(r["won"] for r in rows)
    return dict(
        offers=len(rows),
        submitted=sum(r["submitted"] for r in rows),
        valid=len(successes),
        wins=wins,
        fraction=wins / len(rows),
        seconds=seconds,
        rate=wins / seconds,
        refused=sum(r["status"] == 429 for r in rows),
        timeouts=sum(r["status"] == 504 for r in rows),
        disconnected=sum(r["disconnected"] for r in rows),
        moved=sum(r["moved"] for r in rows),
        prompt=sum(r["prompt"] for r in rows),
        hits=sum(r["hit"] or 0 for r in rows),
        received=sum(r["output"] for r in rows),
        gap95=percentile(gaps, 0.95),
        **quant(successes, "ttft"),
        **quant(successes, "e2e"),
        **quant(rows, "disposition"),
        **quant(rows, "cleanup"),
        **quant(rows, "send_lag"),
    )


def summaries(index, durations, traces):
    pools = defaultdict(list)
    for key in index:
        env, mode, width, rep, path = key
        for i in (rep, "pooled"):
            pools[env, mode, width, i, path].append(key)
    for (env, mode, width, rep, path), keys in pools.items():
        rows = [r for k in keys for r in index[k]]
        seconds = sum(durations[k] for k in keys)
        header = dict(environment=env, mode=mode, width=width, rep=rep, path=path)
        for kind in ("all", *LIMITS):
            part = [r for r in rows if kind == "all" or r["kind"] == kind]
            if part:
                yield "delivery", dict(**header, kind=kind, **summary(part, seconds))
        if path != "direct":
            cpu = sum(traces[k]["cpu_ms"] for k in keys)
            wait = sum(traces[k]["gate"]["queue_ms"] for k in keys)
            yield (
                "gateway",
                dict(
                    **header,
                    offers=len(rows),
                    cpu_ms=cpu,
                    cpu_per_offer=cpu / len(rows),
                    queue_total=wait,
                    queue_per_offer=wait / len(rows),
                    **quant(rows, "queue"),
                    **quant(rows, "prepare"),
                    **quant(rows, "backend"),
                    **quant(rows, "cleanup"),
                ),
            )


def load_runs(runs):
    result = {}
    identity = {}
    for run in runs:
        source = run / "source.tar.gz"
        with tarfile.open(source) as tf:
            for f in (
                "plans/phase21-gateway-overhead.md",
                "src/inference_lab/main.py",
                "src/inference_lab/admission.py",
                "benchmarks/overhead_trial.py",
                "benchmarks/overhead_proxy.py",
                "benchmarks/overhead_cases.py",
                "experiments/overload.json",
            ):
                require(tf.extractfile(f).read() == Path(f).read_bytes(), "Trial source drift")
        hosts = [run / role / "out" for role in ROLES]
        for host in hosts:
            manifest(host)
            require((host / "source-sha256.txt").read_text().strip() == sha(source), "Wrong source")
            require(
                (host / "models.env").read_bytes() == Path("serving/models.env").read_bytes(),
                "Different checkpoint",
            )
            for f in ("gpu.txt", "version.txt", "model.sha256"):
                raw = (host / f).read_text()
                require(identity.setdefault(f, raw) == raw, "Runtime drift")
            require(
                "NVIDIA L4" in identity["gpu.txt"]
                and identity["version.txt"].split()[0] == "0.35.0"
                and identity["model.sha256"].split()[0] == TOKENIZER,
                "Unexpected GPU or build",
            )
        failed = any((h / "exit-code.txt").read_text().strip() != "0" for h in hosts)
        for tag in sorted({p.name for h in hosts for p in h.iterdir() if p.is_dir()}):
            rep = int(tag.split("-")[-1])
            require(tag == f"overhead-{rep}" and rep not in result, "Duplicate or invalid cell")
            pair = [h / tag for h in hosts]
            wanted = {c.name + ".json.gz" for c in cases(rep)}
            found = {p.name for p in pair[0].glob("*.json.gz")}
            if found != wanted or not all((p / "engine.log").exists() for p in pair):
                require(failed and found <= wanted, "Partial cell")
                continue
            for h, folder in enumerate(pair):
                engine(folder, "equal", h)
            result[rep] = pair
    require(set(result) == set(range(3)), "Missing repetitions")
    return result


def workers(case, data, rows):
    for h in range(2):
        before, after = data["before"][h], data["after"][h]
        own = [r for r in rows if r["lane"] == h]
        primes = [j for j in case.jobs() if j["prime"] == h]
        require(sum(len(j["prompt"]) for j in primes) == data["primed"][h], "Preparation mismatch")

        def change(metric, before=before, after=after, **labels):
            a, b = [total(t, "vllm:" + metric, **labels) for t in (before, after)]
            require(a is not None and b is not None and b >= a, "Counter mismatch " + metric)
            return int(b - a)

        if case.mode != "cancel":
            work = reconcile(before, after, own)
            require(work["preemptions"] == 0 and not work["extra"], "Unexpected preemption")
        else:
            work = dict(
                completed=0,
                prompt=sum(r["prompt"] for r in own),
                local=0,
                computed=change("prompt_tokens_by_source_total", source="local_compute"),
                output=change("generation_tokens_total"),
                preemptions=change("num_preemptions_total"),
                queue_ms=None,
                extra=0,
            )
            require(
                work["computed"] == work["prompt"]
                and change("prompt_tokens_total") == work["prompt"]
                and change("prompt_tokens_by_source_total", source="local_cache_hit") == 0
                and change("prompt_tokens_by_source_total", source="external_kv_transfer") == 0
                and change("request_success_total", finished_reason="length") == 0
                and change("request_success_total", finished_reason="stop") == 0
                and not work["preemptions"]
                and work["output"] >= len(own),
                "Uncharged disconnect",
            )
        require(
            total(after, "vllm:num_requests_running") == 0
            and total(after, "vllm:num_requests_waiting") == 0,
            "Backend did not drain",
        )
        yield dict(
            lane=h,
            submitted=len(own),
            prime_tokens=data["primed"][h],
            prime_calls=len(primes),
            prime_ms=data["prime_ms"],
            **work,
        )


def schedule(folder, work):
    steps = iterations((folder / "engine.log").read_text())
    require(
        steps
        and steps[0][0] == 0
        and all(0 < s[1] + s[3] <= 8 and 0 < s[2] + s[4] <= 2048 for s in steps),
        "Scheduler configuration or gaps",
    )
    # Each scored burst is drained. Warm-up used two 128-token prompts per host.
    # Each successful prompt makes its first token in prefill. Aborts may leave
    # scheduled work beyond the last delivered token, so count those separately.
    cursor = 0

    def consume(context, decode):
        nonlocal cursor
        while context or decode:
            require(cursor < len(steps), "Truncated measured iteration log")
            step = steps[cursor]
            context -= step[2]
            decode -= step[4]
            require(context >= 0 and decode >= 0, "Worker log exceeds measured work")
            cursor += 1

    consume(256, 14)
    for w in work:
        start = cursor
        consume(w["prime_tokens"], 0)
        if w["mode"] == "cancel":
            initial = cursor
            context = w["computed"]
            while cursor < len(steps) and (context or not steps[cursor][2]):
                context -= steps[cursor][2]
                cursor += 1
                require(context >= 0, "Unexpected disconnect prefill")
            require(context == 0, "Lost disconnect work")
            decode = sum(x[4] for x in steps[initial:cursor])
            w["abort_extra"] = decode + w["submitted"] - w["output"]
            require(0 <= w["abort_extra"] <= 2 * w["submitted"], "Disconnect counter drift")
        else:
            consume(w["computed"], w["output"] - w["completed"])
            w["abort_extra"] = 0
        w["iterations"] = cursor - start
    tail = steps[cursor:]
    require(
        len(tail) in range(2, 5)
        and sum(s[2] for s in tail) == 128
        and sum(s[4] for s in tail) == len(tail) - 1,
        "Unexpected end probe",
    )
    return dict(
        iterations=len(steps),
        context=sum(s[2] for s in steps),
        decode=sum(s[4] for s in steps),
        probe_missing=4 - len(tail),
    )


def reduce_trials(fixed, runs, dest):
    tables = defaultdict(list)
    index = {}
    durations = {}
    traces = {}
    inputs = {"fixed": {i: [fixed / f"overhead-{i}"] for i in range(3)}}
    if runs:
        inputs["live"] = load_runs(runs)
    for env, cells in inputs.items():
        for rep, folders in sorted(cells.items()):
            orders = [[], []]
            root = folders[0]
            require(
                {p.name for p in root.glob("*.json.gz")}
                == {c.name + ".json.gz" for c in cases(rep)},
                "Invalid group inventory",
            )
            previous = 0
            for case in cases(rep):
                info = dict(
                    environment=env, mode=case.mode, width=case.width, rep=rep, path=case.path
                )
                key = env, case.mode, case.width, rep, case.path
                data = read(root / (case.name + ".json.gz"))
                require(data["start"] >= previous, "Path order or drain drift")
                previous = data["observed_end"]
                rows = list(score(case, data, env == "live"))
                index[key] = rows
                traces[key] = data["trace"]
                end = max(
                    [r["finish"] for r in data["rows"]]
                    + [r["closed"] for r in data["trace"].get("records", {}).values()]
                )
                durations[key] = end - data["start"]
                for row in rows:
                    tables["requests"].append(
                        dict(
                            **info,
                            **{k: v for k, v in row.items() if k not in ("signature", "gaps")},
                        )
                    )
                if env == "live":
                    for w in workers(case, data, rows):
                        orders[w["lane"]].append(dict(**info, **w))
            if env == "live":
                for h, folder in enumerate(folders):
                    tables["schedules"].append(dict(rep=rep, lane=h, **schedule(folder, orders[h])))
                    tables["workers"].extend(orders[h])
    for name, r in pair_tables(index):
        tables[name].append(r)
    for name, r in summaries(index, durations, traces):
        tables[name].append(r)
    dest.mkdir(exist_ok=True, parents=True)
    for name, records in tables.items():
        write(dest / f"{name}.csv", records)
        print(name, len(records))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("fixed", type=Path)
    parser.add_argument("runs", nargs="*", type=Path)
    args = parser.parse_args()
    reduce_trials(args.fixed, args.runs, args.destination)
