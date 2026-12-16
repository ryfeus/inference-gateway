"""Frozen two-replica tier workload and online placement rules."""

from dataclasses import dataclass

from pressure_cases import digest
from scheduling import CLASSES, ids
from split_cases import require

SEEDS = (2001, 2002, 2003)
MIXES = {"balanced": (6, 6), "batch": (24, 4), "reversal": (8, 4)}
MODES = ("equal", "ranked", "tiered", "ranktier")
BATCH = ("background", "offline")
LATENCY = ("routing", "interactive")
BURST_MS = 1500


def rotate(seq, offset):
    i = offset % len(seq)
    return seq[i:] + seq[:i]


def budgets(mode):
    require(mode in MODES, "Unknown configuration")
    return (512, 4096) if mode in ("tiered", "ranktier") else (2048, 2048)


def groups(mode, rep):
    budgets(mode)
    require(rep in range(3), "Unknown repeat")
    policies = ("priority",) if mode.startswith("rank") else ("shared", "dedicated", "adaptive")
    return [(policy, mix) for policy in rotate(policies, rep) for mix in rotate(list(MIXES), rep)]


@dataclass(frozen=True)
class Offer:
    seq: int
    kind: str
    wave: str
    at: int
    size: int
    output: int
    seed: str

    @property
    def home(self):
        return int(self.kind in BATCH)

    def payload(self, policy):
        prompt = ids(self.seed, self.size)
        return dict(
            prompt=prompt,
            sha=digest(prompt),
            kind=self.kind,
            output=self.output,
            priority=CLASSES[self.kind]["priority"] if policy == "priority" else 0,
        )


def offers(mix, rep):
    require(rep in range(3) and mix in MIXES, "Unknown trace")
    batch, first = MIXES[mix]
    result = []

    def add(kind, wave, at, size, output):
        seq = len(result)
        seed = f"tier/{SEEDS[rep]}/{mix}/{seq}"
        result.append(Offer(seq, kind, wave, at, size, output, seed))

    for _ in range(4):
        add("interactive", "ongoing", 0, 512, 384)
    for i in range(batch):
        add(BATCH[i % 2], "batch", BURST_MS + 25 * i, 8192, (96, 192)[i % 2])
    for i in range(first):
        add(LATENCY[i % 2], "first", 2250 + 100 * i, 4096, (10, 192)[i % 2])
    if mix == "reversal":
        for i in range(18):
            add(LATENCY[i % 2], "second", 24000 + 100 * i, 8192, (10, 192)[i % 2])
    return result


class Router:
    """Update synchronously so releases cannot race reservation or completion."""

    def __init__(self, policy):
        require(policy in ("shared", "priority", "dedicated", "adaptive"), "Unknown placement")
        self.policy = policy
        self.pending = {}
        self.load = [0, 0]
        self.cursor = 0

    def issue(self, offer):
        require(offer.seq == self.cursor, "Out of order or duplicate offer")
        self.cursor += 1
        h = offer.home
        if self.policy in ("shared", "priority"):
            h = offer.seq % 2
        elif self.policy == "adaptive":
            home, other = self.load[h], self.load[1 - h]
            if home >= 4 and home - other >= 3 and other < 6:
                h = 1 - h
        self.pending[offer.seq] = h
        self.load[h] += 1
        return h

    def finish(self, seq):
        require(seq in self.pending, "Unknown or duplicate completion")
        self.load[self.pending.pop(seq)] -= 1
