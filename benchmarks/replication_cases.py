"""Paired open-loop Phase 17B offers and a placement model independent of engine hits."""

import json
from collections import Counter
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from pressure_cases import labeled
from residency_cases import SEEDS, digest, replay
from route_cases import Residency, require

RAMP = json.loads(Path("experiments/overload.json").read_text())
POLICIES = ("round_robin", "fewest", "least_work", "home", "cache_first", "predicted", "copy")
SLOTS = {"below": 24, "at": 16, "above": 12, "public": 32}
OUTPUTS = {"routing": 10, "interactive": 96, "background": 128, "offline": 192}
CLASSES = ("background", "offline", "interactive", "routing")
FREEZE = Path("experiments/replication-freeze.json")


@dataclass(frozen=True)
class Request:
    seq: int
    at: int
    phase: str
    kind: str
    owner: int
    key: str
    prefix: int
    tokens: int
    outputs: int
    shared: bool

    @property
    def limits(self):
        target = RAMP["classes"][self.kind]
        return 1000 * target["ttft_s"], 1000 * target["completion_s"]

    def copy(self):
        require(self.shared, "Unique key")
        return replace(self, seq=-1 - self.seq, tokens=self.prefix + 32, outputs=1)


def ramp(rep):
    seq = at = rotate = 0
    for stage in RAMP["stages"]:
        for i in range(stage["offers"]):
            hot = (rep + int(seq >= 20)) % 2
            kind = CLASSES[(i + rep) % 4]
            unique = seq % 4 == 0
            if unique:
                number = 100 + seq
            elif seq % 4 == 2:
                number = 2 + (rotate + rep) % 6
                rotate += 1
            else:
                number = hot
            prefix = 8192 if unique else 4096
            key = str(SEEDS[rep] * 1000 + number)
            owner = (seq // 4 + rep) % 2 if unique else number % 2
            yield Request(
                seq,
                at,
                stage["name"],
                kind,
                owner,
                key,
                prefix,
                prefix + 32,
                OUTPUTS[kind],
                not unique,
            )
            seq += 1
            at += stage["spacing_s"] * 80


def prepare(workload, rep, encode, window):
    offers = []
    prompts = {}
    if workload == "public":
        for i, row in enumerate(replay(window, SEEDS[rep], False)):
            ids = row["ids"]
            hot = row["role"] == "hot"
            size = 6144 if hot else min(2048, (len(ids) - 1) // 512 * 512)
            key = digest(ids[:size]) if size else f"single-{i}"
            item = Request(
                i,
                round(row["at"] * 1000),
                "public",
                "routing" if hot else "interactive",
                int(key[:8], 16) % 2 if size else i % 2,
                key,
                size,
                len(ids),
                row["outputs"],
                size >= 2048,
            )
            offers.append(item)
            prompts[i] = (ids, None)
    else:
        require(workload in SLOTS, "Unknown pressure")
        for item in ramp(rep):
            head, tail, label = labeled(encode, item.prefix, int(item.key), item.seq + 100)
            prompts[item.seq] = (head + tail, label)
            offers.append(item)
    for item in offers:
        if item.shared:
            ids = prompts[item.seq][0][: item.prefix]
            prompts[item.copy().seq] = (ids + [9000 + item.seq] + [220] * 31, None)
    return offers, prompts


def inputs(offers, prompts):
    return digest(
        [asdict(r) for r in offers]
        + [[idx, digest(ids), label] for idx, (ids, label) in sorted(prompts.items())]
    )


def service(costs, r, warm):
    return costs[f"{r.tokens}/{r.prefix}/{r.outputs}"][int(warm)]


class Router:
    def __init__(self, policy, capacity, costs):
        require(policy in POLICIES, "Unknown placement")
        self.policy = policy
        self.costs = costs
        self.resident = [Residency(capacity, []) for _ in range(2)]
        self.pending = [{}, {}]
        self.seen = Counter()
        self.dispatched = set()

    def estimates(self, r, now):
        result = []
        for cache, pending in zip(self.resident, self.pending, strict=True):
            wait = sum(max(0, finish - now) for _, finish in pending.values())
            warm = r.prefix > 0 and r.key in cache.entries
            result.append(
                dict(count=len(pending), warm=warm, wait=wait, service=service(self.costs, r, warm))
            )
        return result

    def admit(self, r, lane, now, estimates):
        require(r.seq not in self.dispatched, "Duplicate dispatch")
        self.dispatched.add(r.seq)
        self.pending[lane][r.seq] = (r.key, now + estimates[lane]["service"])

    def place(self, r, now):
        require(r.seq >= 0 and r.seq not in self.dispatched, "Duplicate offer")
        e = self.estimates(r, now)

        def rank(h):
            a = e[h]
            score = {
                "round_robin": (h != r.seq % 2,),
                "home": (h != r.owner,),
                "fewest": (a["count"],),
                "least_work": (a["wait"],),
                "cache_first": (not a["warm"], a["wait"]),
            }
            return (*score.get(self.policy, (a["wait"] + a["service"],)), h != r.owner)

        lane = min((0, 1), key=rank)
        self.admit(r, lane, now, e)
        actions = [(r, lane, e)]
        other = 1 - lane
        self.seen[r.key] += 1
        if (
            self.policy == "copy"
            and r.shared
            and self.seen[r.key] == 2
            and not e[other]["warm"]
            and not any(k == r.key for k, _ in self.pending[other].values())
        ):
            extra = r.copy()
            estimates = self.estimates(extra, now)
            self.admit(extra, other, now, estimates)
            actions.append((extra, other, estimates))
        return actions

    def finish(self, r, lane, ok):
        require(r.seq in self.pending[lane], "Unknown or repeated completion")
        del self.pending[lane][r.seq]
        if ok and r.prefix:
            self.resident[lane].touch(r.key, r.prefix)
