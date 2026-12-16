"""Phase 24 private extraction. Only aggregate measurements leave the archive tree."""

import json
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

import failover_report
import replication_report
import split_report
from fleet_calibration import need, rows, sha
from report import percentile
from route_cases import LIMITS
from route_report import read
from route_trial import Client
from sglang_report import verify
from split_cases import SHAPES

PINS = Path("experiments/cost-archives.json")
ROOTS = dict(
    zip(
        ("1", "3", "5", "14", "15", "17B", "19", "20"),
        (
            Path("results") / p
            for p in (
                "2026-12-09-l4",
                "2026-12-09-l4-prefill",
                "2026-12-10-l4-overload",
                "2026-12-12-l4-disaggregation",
                "2026-12-12-l4-routing",
                "2026-12-13-l4-replication",
                "2026-12-13-l4-failover",
                "2026-12-13-l4-tier-budgets",
            )
        ),
        strict=True,
    )
)
COUNTS = {
    "1": 832,
    "3": 870,
    "5": 648,
    "14": 432,
    "15": 38016,
    "17B": 2835 + 36864,
    "19": 11724,
    "20": 1968,
}


def archives(root):
    index = {sha(p): p.parent for p in root.rglob("SHA256SUMS") if p.is_file()}
    pins = json.loads(PINS.read_bytes())
    need(pins.keys() == ROOTS.keys(), "Incomplete reference inventory")
    for phase, digests in pins.items():
        need(
            len(set(digests)) == len(digests) == (1 if phase in ("1", "3", "5") else 2),
            "Wrong host count",
        )
        if len(digests) == 2:
            folder = ROOTS[phase]
            meta = json.loads((folder / "provenance.json").read_bytes())
            hashes = (
                meta.get("published_sha256")
                or meta.get("tables_sha256")
                or meta["verification"]["sha256"]
            )
            for name, digest in hashes.items():
                if name.endswith(".csv"):
                    need(sha(folder / name) == digest, "Published table drift")
        for digest in digests:
            if len(digests) == 2:
                need(digest in (ROOTS[phase] / "provenance.json").read_text(), "Unknown archive")
            need(digest in index, f"Restore Phase {phase} manifest {digest}")
            verify(index[digest], digest)
        print("Verified", phase, flush=True)
        yield phase, index[digests[0]]


def gaps(events):
    return [b["ms"] - a["ms"] for a, b in pairwise([e for e in events if e["ids"]])]


def stream(seq, kind, r, lag, tokens):
    need(
        r["ok"]
        and r["usage"]["completion_tokens"] == tokens == sum(len(e["ids"]) for e in r["events"]),
        "Incomplete stream",
    )
    ttft = lag + r["ttft_ms"]
    return (
        seq,
        kind,
        int(ttft <= 12000 and lag + r["latency_ms"] <= 45000),
        tokens,
        ttft,
        gaps(r["events"]),
    )


def early(phase, root):
    if phase == "1":
        for s in rows(ROOTS[phase] / "summary.csv"):
            group = root / s["label"]
            config = json.loads((group / "group.json").read_bytes())
            need(float(s["elapsed_s"]) == config["elapsed_s"], "Phase 1 clock")
            items = [
                json.loads(line) for line in (group / "requests.jsonl").read_text().splitlines()
            ]
            offers = [
                stream(r["index"], "interactive", r, 1000 * (r["started_s"] - r["arrival_s"]), 32)
                for r in items
            ]
            yield (
                s["label"].split("-r")[0],
                "direct",
                int(s["repeat"]),
                s["label"],
                float(s["elapsed_s"]),
                offers,
            )
    elif phase == "3":
        for path in sorted(root.glob("*-b*-s*/c*-r*-*/streams.json")):
            info = json.loads((path.parent / "group.json").read_bytes())
            data = json.loads(path.read_bytes())
            group = path.parent.name
            name = group.split("-")[0] + " " + info["condition"]
            release = info["release_s"]
            start = min([release] + [r["start_s"] for r in data["incumbents"]])
            offers = []
            ends = []
            for role, n in (("incumbents", 256), ("arrivals", 32)):
                for r in data[role]:
                    lag = 1000 * (r["start_s"] - release) if role == "arrivals" else 0
                    offers.append(stream(len(offers), role, r, lag, n))
                    ends.append(r["start_s"] + r["latency_ms"] / 1000)
            yield name, path.parent.parent.name, info["repeat"], group, max(ends) - start, offers
    else:
        requests = rows(root / "requests.csv")
        for r in rows(root / "repeats.csv"):
            p, rep = r["policy"], r["repeat"]
            items = []
            for item in requests:
                if (item["policy"], item["repeat"]) != (p, rep):
                    continue
                seq = int(item["seq"])
                events = []
                if item["state"] == "completed":
                    events = json.loads(
                        (root / f"{p}-r{rep}" / f"stream-{seq:02}.json").read_bytes()
                    )["events"]
                win = int(item["slo_met"] == "True")
                first = (
                    1000 * (float(item["first"]) - float(item["arrival"]))
                    if item["first"]
                    else None
                )
                items.append((seq, item["kind"], win, int(item["output"]), first, gaps(events)))
            need(
                sum(i[2] for i in items) == int(r["successful"]) and len(items) == 36,
                "Overload drift",
            )
            yield "ramp", p, int(rep), "ramp", float(r["seconds"]), items


def disaggregation(root):
    observed = defaultdict(int)
    for v in rows(ROOTS["14"] / "offers.csv"):
        if v["won"]:
            observed[v["arm"], int(v["repeat"]), v["group"]] += int(v["won"])
    for r in rows(ROOTS["14"] / "runs.csv"):
        arm, rep, name = r["arm"], int(r["repeat"]), r["group"]
        if name not in (*SHAPES, "mixed", "seeded"):
            continue
        g = read(root / f"{arm}-{rep}" / f"{name}.json.gz")
        offers = []
        for item in g["rows"]:
            v = split_report.offer(item, name, g["release"])
            offers.append(
                (v["seq"], v["kind"], v["won"], v["output"], v["first_ms"], gaps(item["events"]))
            )
        need(
            len(offers) == int(r["offered"])
            and sum(x[2] for x in offers) == observed[arm, rep, name],
            "Split drift",
        )
        yield name, arm, rep, name, g["seconds"], offers


def routing(phase, root):
    controls = ROOTS[phase] if phase == "15" else ROOTS[phase] / "controls"
    for row in rows(controls / "groups.csv"):
        arm, rep, order, p, shock = (row[k] for k in ("arm", "repeat", "order", "policy", "shock"))
        name = f"{order}-{p}-{shock}"
        g = read(root / f"{arm}-{rep}" / f"{name}.json.gz")
        offers = []
        for r in g["rows"]:
            if r["phase"] == "trigger":
                continue
            ok = r["status"] == "ok"
            win = ok and r["correct"] and r["finish"] - r["at"] <= LIMITS[r["prefix"]]
            first = r["finish"] - r["at"] if ok else None
            offers.append((r["seq"], f"{r['prefix']} tokens", int(win), 1, first, []))
        need(
            len(offers) == int(row["offered"]) and sum(x[2] for x in offers) == int(row["wins"]),
            "Routing drift",
        )
        yield f"{arm} {order} {shock}", p, int(rep), name, float(row["seconds"]), offers


def replication(root, tokenizer, window_file):
    window = json.loads(window_file.read_bytes())
    need(
        replication_report.digest(window)
        == "76cb97be6ba3245ed35231fc98ec85eec567144a2be6208634087ccb1a0f1495",
        "Wrong trace window",
    )
    for row in rows(ROOTS["17B"] / "groups.csv"):
        arm, rep, p = row["arm"], int(row["repeat"]), row["policy"]
        data = read(root / f"{arm}-{rep}" / f"{p}.json.gz")
        requests, prompts = replication_report.prepare(
            arm, rep, lambda s: tokenizer.encode(s, add_special_tokens=False).ids, window
        )
        issued = replication_report.verify_dispatch(
            data, requests, prompts, p, replication_report.SLOTS[arm]
        )
        offers = []
        for item in data["rows"]:
            if item["seq"] >= 0:
                x = replication_report.score(issued[item["seq"]], item, tokenizer)
                offers.append(tuple(x[k] for k in ("seq", "kind", "won", "output", "ttft", "gaps")))
        need(
            len(offers) == int(row["offers"]) and sum(x[2] for x in offers) == int(row["wins"]),
            "Replication drift",
        )
        yield arm, p, rep, arm, max(i["finish"] for i in data["rows"]) / 1000, offers
    yield from routing("17B", root)


def failover(root, tokenizer):
    lab = Client(None, None, None, tokenizer)
    for tag, cases in failover_report.matrix():
        for c in cases:
            g = read(root / tag / f"{c.name}.json.gz")
            offers = []
            for offer, r in zip(c.offers(), g["rows"], strict=True):
                x = failover_report.score(c, offer, r, lab)
                offers.append(tuple(x[k] for k in ("seq", "kind", "won", "output", "ttft", "gaps")))
            group = "refusals" if c.fault in ("429", "503", "saturation") else c.fault
            yield (
                group,
                c.policy,
                c.rep,
                f"{tag}/{c.name}",
                max(r["finish"] for r in g["rows"]) / 1000,
                offers,
            )


def tiers(root):
    offers = defaultdict(dict)

    def key(r):
        return r["policy"], r["mix"], r["budget"], int(r["rep"])

    for r in rows(ROOTS["20"] / "requests.csv"):
        offers[key(r)][int(r["seq"])] = r
    for group in rows(ROOTS["20"] / "groups.csv"):
        p, mix, budget, rep = key(group)
        mode = {
            ("equal", False): "equal",
            ("equal", True): "ranked",
            ("split", False): "tiered",
            ("split", True): "ranktier",
        }[budget, p == "priority"]
        data = read(root / f"{mode}-{rep}" / f"{p}-{mix}.json.gz")
        items = []
        for item in data["rows"]:
            r = offers[key(group)][item["seq"]]
            need(item["kind"] == r["kind"] and item["output"] == int(r["output"]), "Tier mismatch")
            items.append(
                (
                    item["seq"],
                    r["kind"],
                    int(r["won"]),
                    int(r["output"]),
                    float(r["ttft_ms"]),
                    gaps(item["events"]),
                )
            )
        need(
            len(items) == int(group["offers"]) and sum(x[2] for x in items) == int(group["wins"]),
            "Tier drift",
        )
        yield mix, f"{p} {budget}", rep, mix, data["seconds"], items


def aggregate(phase, groups):
    """Each class keeps the group's entire drain. Never sum those costs across classes."""
    seen = set()
    totals = defaultdict(list)
    duration = defaultdict(float)
    for scenario, policy, rep, tag, seconds, items in groups:
        group = scenario, policy, rep, tag
        need(group not in seen and 0 < seconds < 86400 and items, "Duplicate or invalid group")
        seen.add(group)
        need(len({r[0] for r in items}) == len(items), "Duplicate logical offer")
        for kind in ["all", *sorted({i[1] for i in items})]:
            for repeat in (str(rep), "pooled"):
                key = scenario, policy, repeat, kind
                duration[key] += seconds
                totals[key].extend(i for i in items if kind == "all" or i[1] == kind)
    for (s, p, r, k), items in sorted(totals.items()):
        first = [i[4] for i in items if i[4] is not None]
        pauses = [t for i in items for t in i[5]]
        yield dict(
            phase=phase,
            workload=s,
            policy=p,
            repeat=r,
            kind=k,
            seconds=duration[s, p, r, k],
            offers=len(items),
            wins=sum(i[2] for i in items),
            tokens=sum(i[3] for i in items if i[2]),
            ttft95_ms=percentile(first, 0.95),
            gap95_ms=percentile(pauses, 0.95),
        )


def extract(root, tokenizer):
    from tokenizers import Tokenizer

    need(sha(tokenizer) == replication_report.TOKENIZER, "Tokenizer drift")
    tok = Tokenizer.from_file(str(tokenizer))
    for phase, path in archives(root):
        if phase in ("1", "3", "5"):
            groups = early(phase, path)
        elif phase == "14":
            groups = disaggregation(path)
        elif phase == "15":
            groups = routing(phase, path)
        elif phase == "17B":
            groups = replication(path, tok, root / "17a/replay.json")
        elif phase == "19":
            groups = failover(path, tok)
        else:
            groups = tiers(path)
        table = list(aggregate(phase, groups))
        need(
            sum(r["offers"] for r in table if r["kind"] == "all" and r["repeat"] == "pooled")
            == COUNTS[phase],
            f"Incomplete Phase {phase}",
        )
        yield from table
