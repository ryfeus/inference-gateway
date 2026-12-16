"""Registered workload, case identities and isolated single-scope placement."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from random import Random

PATHS = ("direct", "forward", "admit", "track", "route")
LIMITS = json.loads(Path("experiments/overload.json").read_text())["classes"]
SEEDS = (2101, 2102, 2103)
WIDTHS = (1, 4, 24)


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(tokens):
    return hashlib.sha256(json.dumps(tokens, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Case:
    rep: int
    mode: str
    width: int
    path: str

    @property
    def forced(self):
        return self.mode in ("warm", "cold")

    @property
    def name(self):
        return f"{self.mode}-{self.width}-{self.path}"

    @property
    def output(self):
        return 8 if self.forced else (32 if self.mode == "active" else 128)

    def jobs(self):
        for seq in range(4 if self.mode == "cancel" else 48):
            key = f"{SEEDS[self.rep]}/{self.mode}/{self.width}/{seq}"
            rng = Random(key)
            head = rng.choices(range(1000, 19000), k=1024 if self.mode == "active" else 512)
            prompt = head + rng.choices(range(1000, 19000), k=16)
            h = (seq + self.rep) % 2
            warm = h if self.mode == "warm" else None
            if self.mode == "active" and (seq // 2 + self.rep) % 2 == 0:
                warm = h ^ ((seq // 4) % 2)
            yield dict(
                seq=seq,
                key=key,
                kind=list(LIMITS)[(seq + seq // 4 + self.rep) % 4],
                at=1000 * (seq // 24) if self.mode == "active" else 0,
                home=h,
                prime=warm,
                prompt=prompt,
                output=self.output,
            )


def cases(rep):
    require(rep in range(len(SEEDS)), "Unknown repeat")
    conditions = [(mode, width) for width in WIDTHS for mode in ("warm", "cold")]
    conditions.extend([("active", 24), ("cancel", 1)])
    for i, (mode, width) in enumerate(conditions):
        for path in PATHS if (i + rep) % 2 == 0 else reversed(PATHS):
            yield Case(rep, mode, width, path)


def route(home, load, locations):
    scores = [n + 2 * int(i not in locations) for i, n in enumerate(load)]
    return 1 - home if scores[1 - home] < scores[home] else home
