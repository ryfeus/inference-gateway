"""Verify paired Phase 15 restores and score both hypotheses from client and engine logs."""

import argparse
import gzip
import json
import math
from dataclasses import asdict
from itertools import pairwise, product
from pathlib import Path
from statistics import mean, median

from fleet_calibration import sha
from fleet_report import write
from prefix_cache_report import stage_metrics
from pressure_report import delta, iterations
from report import percentile
from route_cases import (
    BLOCKERS,
    HOT,
    LIMITS,
    ORDERS,
    PRESSURE,
    ROUTERS,
    SHOCKS,
    SIZES,
    choose_probe,
    placement,
    require,
    trace,
)
from split_report import manifest


def read(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


def verify_cell(dirs, arm):
    slots = HOT + int(arm == "spare")
    steps = []
    for folder in dirs:
        conf = json.loads((folder / "config.json").read_bytes())["vllm_config"]
        cache = conf["cache_config"]
        require(
            cache["cache_dtype"] == "auto"
            and cache["enable_prefix_caching"]
            and cache["block_size"] == 64
            and cache["kv_cache_memory_bytes"] == (slots * 1024 + 128) * 147456
            and cache["num_gpu_blocks"] == slots * 16 + 2
            and conf["model_config"]["dtype"] == "torch.bfloat16"
            and conf["model_config"]["enforce_eager"]
            and conf["scheduler_config"]["max_num_batched_tokens"] == 2048
            and not conf.get("kv_transfer_config"),
            "Engine settings changed",
        )
        steps.append(iterations((folder / "engine.log").read_text()))
    return slots, steps


def cells(runs):
    seen = set()
    builds = set()
    for run in runs:
        hosts = [run / role / "out" for role in ("trial", "peer")]
        for root in hosts:
            manifest(root)
            require(
                (root / "source-sha256.txt").read_text().strip() == sha(run / "source.tar.gz"),
                "Source mismatch",
            )
            require(
                (root / "models.env").read_bytes() == Path("serving/models.env").read_bytes(),
                "Model drift",
            )
            require("NVIDIA L4" in (root / "gpu.txt").read_text(), "Hardware drift")
            builds.add(((root / "model.sha256").read_bytes(), (root / "version.txt").read_bytes()))
        require(len(builds) == 1, "Mismatched replicas")
        for d in sorted(p for p in hosts[0].iterdir() if p.is_dir()):
            arm, r = d.name.split("-")
            expected = 6 if arm == "probe" else 1 + len(ORDERS) * len(PRESSURE) * len(SHOCKS)
            if len(list(d.glob("*.json.gz"))) != expected:
                require((hosts[0] / "exit-code.txt").read_text().strip() != "0", "Incomplete cell")
                continue
            require(d.name not in seen, "Duplicate cell")
            seen.add(d.name)
            slots, steps = verify_cell([d, hosts[1] / d.name], arm)
            yield d, arm, int(r), slots, steps
    require(
        seen == {f"{a}-{i}" for a in ("probe", "tight", "spare") for i in range(3)},
        "Incomplete matrix",
    )


def check_answer(r, prefix):
    u = r["usage"]
    require(
        u["completion_tokens"] == 1
        and u["prompt_tokens"] == prefix + 32
        and r["hit"] == u["prompt_tokens_details"]["cached_tokens"]
        and 0 <= r["hit"] <= prefix
        and r["hit"] % 64 == 0
        and r["correct"] == int(r["label"] == r["answer"])
        and r["service"] > 0,
        "Invalid response",
    )


def probes(data, rep, costs):
    seen = set()
    for item in data:
        n, b, h = (item[k] for k in ("prefix", "blocker", "warm"))
        require((n, b, h) not in seen, "Repeated probe")
        seen.add((n, b, h))
        pair = item["pair"]
        for lane, row in enumerate(pair):
            check_answer(row, n)
            require(
                row["lane"] == lane
                and row["hit"] == (n if lane == h else 0)
                and row["sha"] == pair[0]["sha"],
                "Unpaired options",
            )
        choice = choose_probe(h, b, item["decision"], n, costs)
        require(choice == item["choices"], "Post-hoc choice")
        fast = min(r["elapsed"] for r in pair)
        gap = abs(pair[0]["elapsed"] - pair[1]["elapsed"])
        for policy, lane in choice.items():
            r = pair[lane]
            yield dict(
                repeat=rep,
                prefix=n,
                blocker=b,
                warm=h,
                policy=policy,
                lane=lane,
                warm_ms=pair[h]["elapsed"],
                cold_ms=pair[1 - h]["elapsed"],
                gap_ms=gap,
                regret_ms=r["elapsed"] - fast,
                correct=r["correct"],
                correct_pair=sum(p["correct"] for p in pair),
                sha=r["sha"],
            )
    require(seen == set(product(SIZES, BLOCKERS, range(2))), "Missing probe")


def audit(g, inputs):
    items = trace(g["rep"], g["order"])
    rows = g["rows"]
    require(len(items) == len(rows), "Missing offer")
    for item, r in zip(items, rows, strict=True):
        require(all(r[k] == v for k, v in asdict(item).items()), "Offer drift or duplicate")
        require(
            r["lane"] == placement(item, g["policy"], g["shock"], r["estimates"], r["dispatch"]),
            "Routing drift",
        )
        key = g["rep"], g["order"], item.seq
        require(inputs.setdefault(key, r["sha"]) == r["sha"], "Input drift")
        require(
            item.at <= r["dispatch"] <= r["finish"] and math.isfinite(r["finish"]), "Invalid clocks"
        )
        status = (
            "rejected"
            if r["lane"] is None
            else "delay"
            if item.phase == "trigger" and g["shock"] == "delay"
            else "ok"
        )
        require(status == r["status"], "Unexplained loss")
        if status != "rejected":
            require(
                r["dispatch"] <= r["start"] <= r["finish"]
                and r["service"] <= r["finish"] - r["start"] + 0.01,
                "Impossible queue",
            )
        if status == "ok":
            check_answer(r, item.prefix)
    evictions = 0
    for h in range(2):
        a, b = g["before"][h], g["after"][h]
        done = [r for r in rows if r["lane"] == h and r["status"] == "ok"]
        require(
            all(y["start"] >= x["finish"] for x, y in pairwise(done)),
            "Overlapping service",
        )
        stats = stage_metrics(a, b, done)
        require(
            stats == g["stats"][h]
            and delta(a, b, "request_success_total") == len(done)
            and stats["api_cached_tokens"] == stats["local_hit_tokens"]
            and stats["local_hit_tokens"] + stats["computed_prefill_tokens"]
            == stats["prompt_tokens"]
            and not stats["external_hit_tokens"]
            and stats["preemptions"] == 0,
            "Counter mismatch",
        )
        events = delta(a, b, "kv_block_lifetime_seconds_count")
        primed = g["primed"][h]
        require(all(r["hit"] == 0 for r in primed), "Prime hit")
        used = sum(r["usage"]["prompt_tokens"] - 32 for r in primed)
        full = stats["computed_prefill_tokens"] - 32 * len(done)
        displaced = max(0, (used + full - g["slots"] * 1024) // 64)
        require(events == len(done) + displaced, "Block conservation mismatch")
        evictions += displaced
    return evictions


def metrics(group):
    done = [r for r in group if r["status"] == "ok"]
    useful = sum(r["correct"] and r["finish"] - r["at"] <= LIMITS[r["prefix"]] for r in done)
    return dict(
        offered=len(group),
        rejected=len(group) - len(done),
        correct=sum(r["correct"] for r in done),
        wins=useful,
        misses=sum(r["hit"] == 0 for r in done),
        partial=sum(0 < r["hit"] < r["prefix"] for r in done),
        computed=sum(r["prefix"] + 32 - r["hit"] for r in done),
        peak_pending=max(sum(e["outstanding"] for e in r["estimates"]) for r in group),
        queue_p95_ms=percentile([r["start"] - r["at"] for r in done], 0.95),
        p95_ms=percentile([r["finish"] - r["at"] for r in done], 0.95),
        max_dispatch_lag_ms=max(r["dispatch"] - r["at"] for r in group),
    )


def feedback(sweeps, groups):
    keyed = {
        (r["arm"], r["order"], r["repeat"], r["policy"], r["shock"], r["phase"]): r for r in sweeps
    }
    turnover = {
        (r["order"], r["repeat"], r["policy"]): r["evictions"]
        for r in groups
        if r["arm"] == "tight" and r["shock"] == "cold"
    }
    for order, p in product(ORDERS, PRESSURE):
        passes = 0
        for rep in range(3):
            ok = turnover[order, rep, p] > 0
            for phase in ("load3", "load4"):

                def get(shock, arm="tight", order=order, rep=rep, p=p, phase=phase):
                    return keyed[arm, order, rep, p, shock, phase]

                c = get("cold")
                for control in (get("clean"), get("delay")):
                    ok &= (
                        c["computed"] >= 2 * control["computed"]
                        and c["wins"] <= control["wins"] - 0.2 * c["offered"]
                        and c["misses"] + c["partial"] > control["misses"] + control["partial"]
                    )
                excess = c["computed"] - get("clean")["computed"]
                spare = get("cold", "spare")["computed"] - get("clean", "spare")["computed"]
                ok &= excess > 0 and 2 * spare <= excess
            passes += int(ok)
        yield dict(order=order, policy=p, repeats_passed=passes, sustained=int(passes >= 2))


def schedule_audit(steps, requests):
    """Compare every serial chunk. The logger can stop before its final iteration."""
    expected = [min(2048, n - i) for n in requests for i in range(0, n, 2048)]
    missing = len(expected) - len(steps)
    require(
        steps
        and (missing == 0 or (missing == 1 and expected[-1] == 32))
        and all(s == (i, 1, expected[i], 0, 0) for i, s in enumerate(steps)),
        "Iteration schedule mismatch",
    )
    return dict(
        requests=len(requests),
        expected_tokens=sum(requests),
        logged_tokens=sum(s[2] for s in steps),
        logged_iterations=len(steps),
        unlogged_final_tokens=32 * missing,
    )


def reduce_trials(runs, dest):
    reduce_verified(cells(runs), dest)


def reduce_verified(verified, dest, *, export_offers=True):
    """Shared reduction for the Phase 15 matrix and Phase 17B intervention controls."""
    choices, groups, sweeps, offers = [], [], [], []
    inputs = {}
    schedules = []
    replicas = []
    for d, arm, rep, slots, steps in verified:
        calibration = read(d / "calibration.json.gz")
        requirements = set(SIZES + BLOCKERS[1:]) if arm == "probe" else {1024}
        costs = []
        for lane in calibration:
            cost = {}
            for n, w in product(requirements, (False, True)):
                subset = [r for r in lane if r["prefix"] == n and r["warm"] == w]
                require(
                    len(subset) == 3 and all(r["hit"] == n * w for r in subset), "Calibration drift"
                )
                cost[n, w] = median(r["service"] for r in subset)
            costs.append(cost)
        # The first 1K warmup precedes a reset on each worker.
        requests = [[1056] + [r["prefix"] + 32 - r["hit"] for r in lane] for lane in calibration]
        if arm == "probe":
            pairs = read(d / "choices.json.gz")
            choices.extend(probes(pairs, rep, costs))
            for pair in pairs:
                for row in [pair["seed"], pair["block"], *pair["pair"]]:
                    if row:
                        requests[row["lane"]].append(row["usage"]["prompt_tokens"] - row["hit"])
            orderings = [("hotspot", p, "clean") for p in ROUTERS[rep:] + ROUTERS[:rep]]
        else:
            orderings = product(
                ORDERS[::-1] if rep % 2 else ORDERS,
                PRESSURE[rep:] + PRESSURE[:rep],
                ("cold", "delay", "clean") if rep % 2 else SHOCKS,
            )
        cold = {}
        for order, p, shock in orderings:
            g = read(d / f"{order}-{p}-{shock}.json.gz")
            ids = dict(arm=arm, repeat=rep, order=order, policy=p, shock=shock)
            require(
                g["slots"] == slots
                and (g["order"], g["policy"], g["shock"], g["rep"]) == (order, p, shock, rep),
                "Wrong cell",
            )
            evicted = audit(g, inputs)
            for h, stats in enumerate(g["stats"]):
                requests[h].extend(r["usage"]["prompt_tokens"] for r in g["primed"][h])
                work = [
                    r["usage"]["prompt_tokens"] - r["hit"]
                    for r in g["rows"]
                    if r["lane"] == h and r["status"] == "ok"
                ]
                require(sum(work) == stats["computed_prefill_tokens"], "Missing computed work")
                requests[h].extend(work)
                replicas.append(
                    dict(
                        **ids,
                        lane=h,
                        requests=len(work),
                        prompt=stats["prompt_tokens"],
                        local=int(stats["local_hit_tokens"]),
                        computed=sum(work),
                        output=stats["output_tokens"],
                    )
                )
            regular = [r for r in g["rows"] if r["phase"] != "trigger"]
            trigger = next((r for r in g["rows"] if r["phase"] == "trigger"), None)
            if shock == "cold":
                require(trigger["hit"] == 0, "Trigger already cached")
                cold[order, p] = trigger["service"]
            if shock == "delay":
                require(
                    g["pause"] == cold[order, p] and trigger["service"] >= g["pause"] - 0.01,
                    "Unpaired stall",
                )
            wall = max(r["finish"] for r in regular) / 1000
            m = metrics(regular)
            groups.append(
                dict(
                    **ids,
                    **m,
                    seconds=wall,
                    useful_s=m["wins"] / wall,
                    evictions=evicted,
                    priming_ms=g["priming_ms"],
                    trigger_ms=trigger["service"] if trigger else None,
                )
            )
            for phase in dict.fromkeys(r["phase"] for r in regular):
                sweeps.append(
                    dict(**ids, phase=phase, **metrics([r for r in regular if r["phase"] == phase]))
                )
            if not export_offers:
                continue
            for r in g["rows"]:
                offers.append(
                    {
                        **ids,
                        **{
                            k: r.get(k)
                            for k in (
                                "seq",
                                "at",
                                "phase",
                                "owner",
                                "prefix",
                                "key",
                                "sha",
                                "lane",
                                "status",
                                "dispatch",
                                "start",
                                "finish",
                                "hit",
                                "correct",
                            )
                        },
                    }
                )
        for h, scheduled in enumerate(steps):
            schedules.append(
                dict(arm=arm, repeat=rep, lane=h, **schedule_audit(scheduled, requests[h]))
            )
    dest.mkdir(parents=True, exist_ok=True)
    for name, table in [
        ("probes", choices),
        ("groups", groups),
        ("sweeps", sweeps),
        ("offers", offers),
        ("schedules", schedules),
        ("feedback", list(feedback(sweeps, groups))),
    ]:
        if table:
            write(dest / (name + ".csv"), table)
    if not choices:
        write(dest / "replicas.csv", replicas)
        print("Verified", len(groups), "interventions including matched delays")
        return
    for policy in ("home", "fewest", "remaining"):
        values = [r for r in choices if r["policy"] == policy]
        clear = [r for r in values if r["gap_ms"] >= 25]
        print(
            policy,
            len(values),
            "regret ms",
            round(mean(r["regret_ms"] for r in values), 2),
            "clear wins",
            sum(r["regret_ms"] == 0 for r in clear),
            len(clear),
        )
    print("Verified", len(groups), "groups and", len(offers), "offers including triggers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    reduce_trials(args.runs, args.dest)
