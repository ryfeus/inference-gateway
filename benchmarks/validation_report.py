"""Reconcile Phase 22 hardware observations and replay only the selected planning inputs."""

import argparse
import csv
import gzip
import json
from itertools import pairwise
from pathlib import Path
from statistics import mean, median

import tail_report
import validation_planning
from arrival_report import peak
from arrival_trial import SPANS, WIDTH, offers
from fleet_calibration import sha
from fleet_report import write
from overhead_cases import LIMITS, Case, digest, require
from overhead_report import audit_trace
from planning_workloads import load_bursts
from replication_report import reconcile
from report import percentile
from sglang_report import verify
from tail_cases import OFFSETS, registration_offset
from tier_report import engine
from validation_arrivals import matrix, validate_usage
from validation_service import design, jobs


def checked(root):
    verify(root)
    require(
        (root / "exit-code.txt").read_text().strip() == "0"
        and "NVIDIA L4" in (root / "gpu.txt").read_text()
        and (root / "models.env").read_bytes() == Path("serving/models.env").read_bytes(),
        "Failed run or device drift",
    )


def timing(data, rep, block, span, path):
    require(data["id"] == [rep, block, span, path], "Duplicate or out-of-order wave")
    js = offers(rep, block, span)
    validate_usage(data, js)
    trace = audit_trace(Case(rep, "warm", WIDTH, path), data, js)
    rows = []
    for j, r in zip(js, data["rows"], strict=True):
        meta = trace.get(r["key"])
        times = [t for t, ids in r["events"] for _ in ids]
        stamps = [r["at"], r["start"], *times, r["finish"], data["end"]]
        require(
            r["sha"] == digest(j["prompt"])
            and len(times) == 8
            and stamps == sorted(stamps)
            and abs(r["at"] - data["start"] - j["at"] / 1000) < 1e-7,
            "Wrong offsets or payload",
        )
        if path == "forward":
            require(
                meta["lane"] == j["home"]
                and meta["outcome"] == "200"
                and r["start"] <= meta["entered"] <= meta["data"] <= times[0]
                and meta["closed"] <= data["end"],
                "Wrong relay trace",
            )
        first = times[0] - r["at"]
        latency = r["finish"] - r["at"]
        limit = LIMITS[j["kind"]]
        rows.append(
            dict(
                rep=rep,
                block=block,
                span=span,
                path=path,
                seq=j["seq"],
                kind=j["kind"],
                lane=j["home"],
                sha=r["sha"],
                ttft_ms=first * 1000,
                completion_ms=latency * 1000,
                send_lag_ms=(r["start"] - r["at"]) * 1000,
                backend_ms=(meta["data"] - meta["submitted"]) * 1000 if meta else None,
                max_gap_ms=max(b - a for a, b in pairwise(times)) * 1000,
                tokens=digest([n for _, ids in r["events"] for n in ids]),
                won=int(first <= limit["ttft_s"] and latency <= limit["completion_s"]),
            )
        )
    for before, after in zip(data["before"], data["after"], strict=True):
        work = reconcile(before, after, [dict(ok=True, output=8, prompt=528, hit=512)] * 12)
        require(not work["extra"] and not work["preemptions"], "Unexpected worker load")
    seconds = max(r["finish"] for r in data["rows"]) - data["start"]
    wave = dict(
        rep=rep,
        block=block,
        span=span,
        path=path,
        peak=peak(data["rows"]),
        seconds=seconds,
        priming_ms=data["prime_ms"],
        wins=sum(r["won"] for r in rows),
        p95_ms=percentile([r["ttft_ms"] for r in rows], 0.95),
    )
    return rows, wave


def delivery(raw, waves):
    for span in SPANS:
        for path in ("direct", "forward"):
            secs = sum(r["seconds"] for r in waves if (r["span"], r["path"]) == (span, path))
            for kind in LIMITS:
                group = [r for r in raw if (r["span"], r["path"], r["kind"]) == (span, path, kind)]
                wins = sum(r["won"] for r in group)
                yield dict(
                    span=span,
                    path=path,
                    kind=kind,
                    offers=len(group),
                    wins=wins,
                    seconds=secs,
                    rate=wins / secs,
                    ttft_p50=median(r["ttft_ms"] for r in group),
                    ttft_p95=percentile([r["ttft_ms"] for r in group], 0.95),
                    completion_p95=percentile([r["completion_ms"] for r in group], 0.95),
                    worst_gap_ms=max(r["max_gap_ms"] for r in group),
                )


def timing_gate(summary):
    values = {(r["rep"], r["span"]): r["added_ms_p95"] for r in summary}
    require(len(values) == len(summary) == 12, "Missing or repeated span")
    base = values["pooled", 0]
    end = values["pooled", 100]
    improving = sum(values[i, 100] < values[i, 0] for i in range(3))
    return dict(
        repeat_improvements=improving,
        reduction_pct=100 * (base - end) / base if base > 0 else None,
        passed=base > 0 and end <= 0.75 * base and improving >= 2,
    )


def arrivals(pair, dest):
    raw, waves, paired, summary = [], [], [], []
    for rep in range(3):
        a, b = [r / f"arrivals-{rep}" for r in pair]
        for h, folder in enumerate((a, b)):
            engine(folder, "equal", h)
        files = sorted(a.glob("wave-*.json.gz"))
        prev = 0
        groups = {}
        for i, (f, (block, span, path)) in enumerate(zip(files, matrix(rep), strict=True)):
            require(f.name == f"wave-{i:03d}.json.gz", "Wave gap")
            with gzip.open(f) as source:
                data = json.load(source)
            require(prev <= data["start"], "Overlapping waves")
            prev = data["end"]
            rows, wave = timing(data, rep, block, span, path)
            groups.setdefault((block, span), {})[path] = rows
            waves.append(wave)
            raw.extend(rows)
        for (block, span), paths in groups.items():
            for direct, forward in zip(paths["direct"], paths["forward"], strict=True):
                require(
                    all(direct[k] == forward[k] for k in ("seq", "kind", "sha", "lane")),
                    "Unpaired live requests",
                )
                paired.append(
                    dict(
                        rep=rep,
                        block=block,
                        span=span,
                        seq=direct["seq"],
                        kind=direct["kind"],
                        same=int(direct["tokens"] == forward["tokens"]),
                        added_ms=forward["ttft_ms"] - direct["ttft_ms"],
                        completion_ms=forward["completion_ms"] - direct["completion_ms"],
                    )
                )
    for rep in (0, 1, 2, "pooled"):
        for span in SPANS:

            def select(table, rep=rep, span=span):
                return [r for r in table if r["span"] == span and rep in (r["rep"], "pooled")]

            group = select(paired)
            info = dict(
                rep=rep, span=span, pairs=len(group), agreement=sum(r["same"] for r in group)
            )
            for key in ("added_ms", "completion_ms"):
                for q in (50, 95, 99):
                    info[f"{key}_p{q}"] = percentile([r[key] for r in group], q / 100)
            for path in ("direct", "forward"):
                selected = [r for r in select(waves) if r["path"] == path]
                info[path + "_median_peak"] = median(r["peak"] for r in selected)
                info[path + "_wins"] = sum(r["wins"] for r in selected)
                info[path + "_rate"] = info[path + "_wins"] / sum(r["seconds"] for r in selected)
            summary.append(info)
    write(dest / "delivery.csv", list(delivery(raw, waves)))
    write(dest / "streams.csv", raw)
    write(dest / "waves.csv", waves)
    write(dest / "paired.csv", paired)
    write(dest / "timing.csv", summary)
    return timing_gate(summary)


def transition(root, rep):
    marks = [
        (k, int(v))
        for k, v in (line.split() for line in (root / "clock.txt").read_text().splitlines())
    ]
    expected = [
        "prepare",
        "decider_staged",
        "stage_generation",
        "staged",
        "to_generation",
        "generation_ready",
        "to_decider",
        "decider_ready",
    ]
    require(
        [k for k, _ in marks] == expected and all(x[1] < y[1] for x, y in pairwise(marks)),
        "Out-of-order move",
    )
    for tag in ("initial", "returned"):
        h = json.loads((root / f"{tag}-health.json").read_text())
        require(h["policy"] == "fifo" and not h["active"] and not h["queue"], "Not idle")
    c = json.loads((root / "config.json").read_text())["vllm_config"]
    require(
        c["model_config"]["dtype"] == "torch.bfloat16"
        and c["cache_config"]["enable_prefix_caching"]
        and c["scheduler_config"]["max_num_seqs"] == 8
        and c["scheduler_config"]["max_num_batched_tokens"] == 2048,
        "Unexpected service config",
    )
    times = dict(marks)
    return dict(
        rep=rep,
        decider_stage_s=(times["decider_staged"] - times["prepare"]) / 1000,
        generation_stage_s=(times["staged"] - times["stage_generation"]) / 1000,
        to_generation_s=(times["generation_ready"] - times["to_generation"]) / 1000,
        to_decider_s=(times["decider_ready"] - times["to_decider"]) / 1000,
    )


def service(data, rep, level, state):
    require(
        (data["rep"], data["level"], data["state"]) == (rep, level, state), "Mislabeled service"
    )
    terms = []
    for j, r in zip(jobs(rep, level), data["rows"], strict=True):
        a = r["result"]
        usage = a["usage"]
        prompt = len(j["payload"]["prompt"])
        cached = usage["prompt_tokens_details"]["cached_tokens"]
        target = j["payload"]["max_tokens"]
        events = [e["ms"] for e in a["events"] for _ in e["ids"]]
        require(
            all(j[k] == r[k] for k in ("uid", "sha", "at"))
            and a["ok"]
            and usage["prompt_tokens"] == prompt
            and 0 <= cached <= prompt
            and len(events) == usage["completion_tokens"] == target
            and events == sorted(events)
            and a["ttft_ms"] == events[0]
            and r["at"] <= r["start_ms"]
            and r["start_ms"] + events[-1] <= r["end_ms"] <= 180000,
            "Service drift",
        )
        ttft = r["start_ms"] - r["at"] + events[0]
        end = r["end_ms"] - r["at"]
        limit = LIMITS[j["kind"]]
        terms.append(
            dict(
                rep=rep,
                level=level,
                state=state,
                uid=j["uid"],
                kind=j["kind"],
                sha=r["sha"],
                prompt=prompt,
                cached=cached,
                output=target,
                ttft_ms=ttft,
                completion_ms=end,
                finish_ms=r["end_ms"],
                max_gap_ms=max(v - u for u, v in pairwise(events)),
                won=int(ttft <= 1000 * limit["ttft_s"] and end <= 1000 * limit["completion_s"]),
            )
        )
    return terms


def capacities(roots, dest):
    transitions, bursts, all_rows = [], [], []
    baseline = {
        (r["repeat"], r["level"]): r
        for r in load_bursts(validation_planning.BASE)
        if r["variant"] == "recurring" and r["pool"] == "interactive" and r["workers"] == 1
    }
    for rep, root in enumerate(roots):
        transitions.append(transition(root, rep))
        for level, state in design(rep):
            rows = service(
                json.loads((root / f"{level}-{state}.json").read_text()), rep, level, state
            )
            all_rows.extend(rows)
            seconds = max(r["finish_ms"] for r in rows) / 1000
            wins = sum(r["won"] for r in rows)
            bursts.append(
                dict(
                    rep=rep,
                    level=level,
                    state=state,
                    seconds=seconds,
                    offered=len(rows),
                    wins=wins,
                    rate=wins / seconds,
                    simulated_wins=baseline[rep, level]["wins"],
                    useful_tokens=sum(r["won"] * r["output"] for r in rows),
                    cached=sum(r["cached"] for r in rows),
                    prompt=sum(r["prompt"] for r in rows),
                    p95_ms=percentile([r["completion_ms"] for r in rows], 0.95),
                )
            )
    write(dest / "capacity.csv", bursts)
    write(dest / "generation.csv", all_rows)
    write(dest / "moves.csv", transitions)
    validation_planning.replay(transitions, bursts, dest)
    return capacity_gate(bursts)


def capacity_gate(bursts):
    cells = validation_planning.replacements(bursts)
    delta = {}
    for level in (1, 2):
        cold = [cells[r, level, "cold"] for r in range(3)]
        delta[level] = (
            100
            * sum(r["wins"] - r["simulated_wins"] for r in cold)
            / sum(r["offered"] for r in cold)
        )
    extra = [
        sum(cells[r, k, "retained"]["wins"] - cells[r, k, "cold"]["wins"] for k in (1, 2))
        for r in range(3)
    ]
    return dict(
        cold_minus_predicted_pp=delta,
        cold_within_ten_points=all(abs(d) <= 10 for d in delta.values()),
        retained_extra_wins=extra,
        retention_passed=sum(extra) > 0 and sum(n > 0 for n in extra) >= 2,
    )


def tails(roots, dest, private):
    runs, comparisons, summary = [], [], []
    for rep, (root, offset) in enumerate(zip(roots, OFFSETS, strict=True)):
        info = json.loads((root / "design.json").read_text())
        require(info["rep"] == rep and info["offset_ms"] == offset, "Wrong offset")
        local = private / f"tail-{rep}"
        with registration_offset(offset):
            tail_report.prepare(root, local)
            tail_report.replay(local, local)
        for name, target in (("runs", runs), ("comparisons", comparisons)):
            with (local / f"{name}.csv").open() as f:
                target.extend(dict(offset_ms=offset, **r) for r in csv.DictReader(f))
    for offset in (*OFFSETS, "pooled"):
        for step in ("phase12", "calibrated", "observed_order"):
            for condition in ("shifted", "tie", "omit"):
                selected = ("early", "late") if condition == "shifted" else (condition,)
                group = [
                    r
                    for r in comparisons
                    if r["step"] == step
                    and r["condition"] in selected
                    and offset in (r["offset_ms"], "pooled")
                ]
                require(
                    len(group) == len(selected) * (18 if offset == "pooled" else 6),
                    "Missing decision ramp",
                )
                error = median(float(r["p95_ape"]) for r in group)
                goodput = median(float(r["goodput_ape"]) for r in group)
                pp = mean(float(r["attainment_error_pp"]) for r in group)
                summary.append(
                    dict(
                        offset_ms=offset,
                        step=step,
                        condition=condition,
                        n=len(group),
                        median_p95_ape=error,
                        worst_p95_ape=max(float(r["p95_ape"]) for r in group),
                        within_20=sum(float(r["p95_ape"]) <= 20 for r in group),
                        median_goodput_ape=goodput,
                        mean_attainment_error_pp=pp,
                        passed=int(error <= 20 and goodput <= 20 and pp <= 10)
                        if condition != "omit" and step != "observed_order"
                        else None,
                    )
                )
    write(dest / "decisions.csv", runs)
    write(dest / "predictions.csv", comparisons)
    write(dest / "validation.csv", summary)


def analyze(dest, private, roots):
    require(len({r.resolve() for r in roots}) == 5, "Expected five independent archives")
    for root in roots:
        checked(root)
    require(len({sha(root / "SHA256SUMS") for root in roots}) == 5, "Duplicate archive")
    dest.mkdir(exist_ok=True, parents=True)
    private.mkdir(exist_ok=True, parents=True)
    tails(roots[2:], dest, private)
    capacity = capacities(roots[2:], dest)
    timing_result = arrivals(roots[:2], dest)
    (dest / "gates.json").write_text(
        json.dumps(dict(capacity=capacity, timing=timing_result), indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("private", type=Path)
    parser.add_argument(
        "roots", type=Path, nargs=5, help="trial peer check0 check1 check2 output directories"
    )
    args = parser.parse_args()
    analyze(args.dest, args.private, args.roots)
