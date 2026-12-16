"""Fit simulator inputs from single-device controls. No holdout service times here."""

import argparse
import csv
import hashlib
import json
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
from statistics import median

from report import percentile

BASE = Path("results")
SCHED = BASE / "2026-12-09-l4-scheduling"
STATE = BASE / "2026-12-10-l4-state-reuse"
RAM = BASE / "2026-12-11-l4-cache-pressure"
DEC = BASE / "2026-12-11-l4-decision-scheduling"
AGENT = BASE / "2026-12-11-l4-trace-replay"
LOAD = BASE / "2026-12-10-l4-overload"
ANCHORS = Path("experiments/fleet-anchors.json")
SPEC = Path("experiments/fleet.json")
CFG = json.loads(SPEC.read_bytes())
SOURCES = (
    SCHED / "calibration.csv",
    STATE / "registrations.csv",
    DEC / "calibration.csv",
    RAM / "tiers.csv",
    AGENT / "decisions.csv",
    LOAD / "requests.csv",
    LOAD / "repeats.csv",
    DEC / "blocking.csv",
    DEC / "runs.csv",
    DEC / "offers.csv",
    Path("experiments/agent-replay-v1.json"),
    Path("experiments/scheduling.json"),
    Path("experiments/overload.json"),
    Path("serving/models.env"),
    ANCHORS,
    SPEC,
)


def need(condition, message):
    if not condition:
        raise ValueError(message)


def rows(path, **where):
    with path.open() as f:
        return [r for r in csv.DictReader(f) if all(r[k] == str(v) for k, v in where.items())]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract(phase4, phase9c):
    """Only needed to rebuild portable anchors from the original private archives."""
    from sglang_report import REFERENCES, verify

    digest = next(
        a["manifest_sha256"]
        for a in json.loads((AGENT / "provenance.json").read_bytes())["private_archives"]
        if a["arm"] == "decider"
    )
    verify(phase4, REFERENCES["scheduling"])
    verify(phase9c, digest)
    # Count each shared step once using the first active stream as the clock.
    groups = defaultdict(list)
    for rep in range(3):
        root = phase4 / f"native-fcfs-r{rep}"
        jobs = json.loads((root / "trace.json").read_bytes())["requests"]
        streams = []
        for job in jobs:
            payload = json.loads((root / f"stream-{job['seq']:02d}.json").read_bytes())
            events = payload["events"]
            times = [1000 * job["stream_start_s"] + e["ms"] for e in events if e["ids"]]
            need(len(times) == job["output"] and times == sorted(times), "Non-unit delivery")
            streams.append(times)
        for index, times in enumerate(streams):
            for start, end in zip(times[:-1], times[1:], strict=True):
                active = [i for i, t in enumerate(streams) if t[0] <= start and t[-1] >= end]
                if min(active) != index:
                    continue
                tokens = sum(jobs[i]["input"] + bisect_right(streams[i], start) for i in active)
                groups[rep, len(active), tokens // 8192].append((tokens, end - start))
    bins = []
    for (rep, width, _), data in sorted(groups.items()):
        if len(data) >= 20:
            sizes, gaps = zip(*data, strict=True)
            bins.append(
                dict(
                    repeat=rep,
                    width=width,
                    n=len(data),
                    tokens=median(sizes),
                    p50_ms=round(median(gaps), 6),
                    p95_ms=round(percentile(gaps, 0.95), 6),
                )
            )
    shapes = {}
    with (phase9c / "trace.jsonl").open() as f:
        for line in f:
            r = json.loads(line)
            if (r["mode"], r["profile"], r["temperature"], r["repeat"]) == (
                "registered",
                "serial",
                "cold",
                0,
            ):
                shapes[r["split"] + "-" + r["workload"]] = r["cache"]["bytes"]
    return dict(
        phase4_sha256=REFERENCES["scheduling"],
        phase9c_sha256=digest,
        decode=bins,
        state_bytes=shapes,
    )


def mean_rate(data, column, byte_count):
    return median(float(r[column]) / float(r[byte_count]) for r in data)


class Curves:
    def __init__(self):
        anchors = json.loads(ANCHORS.read_bytes())
        probes = rows(SCHED / "calibration.csv")
        self.prefill = {}
        for r in probes:
            if r["variant"] != "tail":
                key = (int(r["input"]), int(r["cached"]))
                self.prefill[key] = 1000 * median(
                    float(p["ttft"])
                    for p in probes
                    if p["input"] == r["input"]
                    and p["cached"] == r["cached"]
                    and p["variant"] != "tail"
                )
        self.bins = anchors["decode"]
        self.widths = sorted({r["width"] for r in self.bins})
        self.steps = {}
        for w in self.widths:
            by_size = defaultdict(list)
            for b in self.bins:
                if b["width"] == w and b["n"] >= 100:
                    by_size[int(b["tokens"] // 8192)].append(b)
            self.steps[w] = sorted(
                (median(r["tokens"] for r in bins), median(r["p50_ms"] for r in bins))
                for bins in by_size.values()
            )
        # Isolated calibration covers widths that do not occur during saturation.
        isolated = defaultdict(list)
        for p in probes:
            n = int(p["output"])
            if n > 1:
                isolated[int(p["input"]) + n / 2].append(
                    1000 * (float(p["e2e"]) - float(p["ttft"])) / (n - 1)
                )
        self.steps[1] = sorted((k, median(v)) for k, v in isolated.items())
        self.widths = sorted(self.steps)
        regs = rows(STATE / "registrations.csv")
        (self.state_unit,) = {int(r["bytes"]) // int(r["rendered_tokens"]) for r in regs}
        self.encodes = sorted(
            (
                n,
                median(
                    float(r["client_ms"])
                    for r in regs
                    if r["tier"] == "gpu" and int(r["rendered_tokens"]) == n
                ),
            )
            for n in {int(r["rendered_tokens"]) for r in regs}
        )
        cal = rows(DEC / "calibration.csv", questions=1)
        self.queries = {int(r["tokens"]): {} for r in cal}
        for r in cal:
            if r["tier"] == "gpu":
                self.queries[int(r["tokens"])][int(r["batch"])] = float(r["service_ms"])
        ram = rows(RAM / "tiers.csv", mode="ram")
        (self.kv_unit,) = {int(r["bytes"]) // int(r["length"]) for r in ram}
        self.read_ms = dict(
            gen=mean_rate(ram, "h2d_ms", "bytes"),
            dec=mean_rate([r for r in cal if r["tier"] == "cpu"], "restore_ms", "tokens")
            / self.state_unit,
        )
        self.write_ms = dict(
            gen=mean_rate(ram, "d2h_ms", "bytes"),
            dec=mean_rate([r for r in regs if r["tier"] == "cpu"], "offload_ms", "bytes"),
        )
        totals = anchors["state_bytes"]
        short = totals["dev-handoff"] // self.state_unit
        long = totals["heldout-handoff"] // self.state_unit - short
        extra = round((totals["heldout-verification"] / self.state_unit - 6 * (short + long)) / 12)
        self.state_proxy = dict(short=short, long=long, extra=extra)

    def step(self, width, tokens):
        nearest = min(self.widths, key=lambda w: abs(w - width))
        return interpolate(self.steps[nearest], tokens)

    def encode(self, tokens):
        # A short state still pays the fixed forward-pass cost.
        return interpolate([(0, self.query(1, 1)), *self.encodes], tokens)

    def query(self, tokens, batch):
        return interpolate(
            [
                (n, interpolate(sorted(costs.items()), batch))
                for n, costs in sorted(self.queries.items())
            ],
            tokens,
        )

    def describe(self):
        return {**vars(self), "prefill": {f"{n}/{h}": v for (n, h), v in self.prefill.items()}}


def interpolate(points, x):
    for (a, lo), (b, hi) in zip(points[:-1], points[1:], strict=True):
        if x <= b:
            return lo + max(0, x - a) / (b - a) * (hi - lo)
    return points[-1][1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase4", type=Path)
    parser.add_argument("phase9c", type=Path)
    args = parser.parse_args()
    ANCHORS.write_text(json.dumps(extract(args.phase4, args.phase9c), indent=2) + "\n")
