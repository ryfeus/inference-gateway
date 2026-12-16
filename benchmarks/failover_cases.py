"""Phase 19 paired synthetic workloads. Times in milliseconds from group release."""

import json
import random
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from route_cases import require

LIMITS = json.loads(Path("experiments/overload.json").read_text())["classes"]
POLICIES = ("reject", "wait", "warm", "cold")
FAULTS = ("healthy", "saturation", "429", "503", "slow")
LENGTHS = {"short": 1024, "long": 8192}
SEEDS = (1901, 1902, 1903)


@dataclass(frozen=True)
class Offer:
    seq: int
    at: int
    role: str
    lane: int
    key: int
    prefix: int
    outputs: int
    safe: bool = False

    @property
    def kind(self):
        return "background" if self.role.endswith("blocker") else "routing"

    @property
    def deadlines(self):
        limits = LIMITS[self.kind]
        return tuple(self.at + 1000 * limits[k] for k in ("ttft_s", "completion_s"))


@dataclass(frozen=True)
class Case:
    rep: int
    prefix: int
    depth: int
    busy: int
    fault: str
    policy: str

    @property
    def name(self):
        return f"{self.depth}-{self.busy}-{self.fault}-{self.policy}"

    @property
    def dead(self):
        return self.fault == "terminated"

    @property
    def base(self):
        return SEEDS[self.rep] * 100

    @property
    def target(self):
        return self.base + 20

    @property
    def jitter(self):
        return random.Random(f"{self.base}/{self.prefix}/{self.depth}/{self.busy}").randint(10, 90)

    def prime(self, lane):
        if lane == 0:
            return [] if self.dead else [(self.base + 30, 1024), (self.target, self.prefix)]
        keys = [(self.base + i, 1024) for i in range(8)]
        if self.prefix < 8192:
            keys.append((self.base + 40, 8192 - self.prefix))
        keys.append((self.target if self.policy == "warm" else self.base + 50, self.prefix))
        require(sum(n for _, n in keys) == 16384, "Wrong fallback capacity")
        return keys

    def offers(self):
        result = []

        def add(at, role, h, key, n=1024, outputs=4):
            result.append(Offer(len(result), at, role, h, key, n, outputs, role == "target"))

        for _ in range(self.depth):
            add(0, "primary_blocker", 0, self.base + 30, outputs=30)
        for i in range(self.busy):
            add(0, "fallback_blocker", 1, self.base + i, outputs=30)
        add(50, "target", 0, self.target, self.prefix, 10)
        for i in range(8):
            add(200 + 120 * i, "existing", 1, self.base + i)
        for i in range(8):
            add(1600 + 350 * i, "return", 1, self.base + i)
        if not self.dead:
            for at in (2000, 3500):
                add(at, "probe", 0, self.base + 30)
        return sorted(result, key=lambda r: r.at)


def cases(tag, terminated=False):
    arm, number = tag.split("-")
    rep = int(number)
    n = LENGTHS[arm]
    require(rep in range(3) and (not terminated or arm == "long"), "Unknown cell")
    policies = POLICIES[rep:] + POLICIES[:rep]
    if terminated:
        for p in policies:
            yield Case(rep, n, 0, 0, "terminated", p)
        return
    for depth, busy, fault, policy in product(
        (1, 5), (0, 4), FAULTS[rep:] + FAULTS[:rep], policies
    ):
        yield Case(rep, n, depth, busy, fault, policy)
