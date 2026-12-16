"""Phase 15 open-loop fixtures and dispatch estimates. All clocks in milliseconds."""

import random
from collections import OrderedDict
from dataclasses import dataclass

SIZES = (1024, 4096, 8192)
BLOCKERS = (0, 512, 2048, 6144)
LIMITS = {1024: 150, 4096: 500, 8192: 1000}
ROUTERS = ("round_robin", "fewest", "home", "remaining")
PRESSURE = ("home", "fewest", "remaining", "guard")
ORDERS = ("cycle", "shuffle")
SHOCKS = ("clean", "cold", "delay")
HOT = 16


def require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Offer:
    seq: int
    at: int
    phase: str
    owner: int
    key: int
    prefix: int = 1024

    @property
    def deadline(self):
        return LIMITS[self.prefix]


def seeds(rep, order):
    if order == "hotspot":
        return [[(1000 + 2 * h + i, n) for i, n in enumerate(SIZES[:2])] for h in range(2)]
    require(order in ORDERS, "Unknown access order")
    return [[(2000 + 100 * rep + h * HOT + i, 1024) for i in range(HOT)] for h in range(2)]


def trace(rep, order):
    """Every policy receives identical labels, turns, owners and release times."""
    table = seeds(rep, order)
    items = []

    def add(at, phase, lane, key):
        items.append(Offer(len(items), at, phase, lane, *table[lane][key]))

    if order == "hotspot":
        # Repeated, skewed bursts followed by a pause. Every owner has both sizes.
        for wave in range(8):
            hot = (rep + wave // 4) % 2
            for i in range(12):
                lane = hot if i < 9 else 1 - hot
                add(wave * 1400 + i * 48, f"wave{wave}", lane, int(i % 3 != 1))
        return items
    t = 0
    for sweep in range(8):
        if sweep == 1:
            # Both workers are drained in a healthy baseline. Reuse the most recent key.
            t += 400
            owner = rep % 2
            add(t, "trigger", owner, HOT - 1)
            t += 10
        phase = "base" if not sweep else f"load{sweep}" if sweep <= 4 else f"recovery{sweep - 4}"
        keys = [list(range(HOT)), list(range(HOT))]
        if order == "shuffle" and sweep:
            for lane, indices in enumerate(keys):
                random.Random(f"phase15/{rep}/{sweep}/{lane}").shuffle(indices)
        for i in range(HOT):
            for h in (rep % 2, 1 - rep % 2):
                add(t, phase, h, keys[h][i])
            t += 80 if sweep <= 4 else 240
    return items


class Residency:
    """Whole-record estimate, updated only when a worker completes a request."""

    def __init__(self, capacity, initial):
        self.capacity = capacity
        self.entries = OrderedDict()
        for key, size in initial:
            self.touch(key, size)

    def touch(self, key, size):
        require(0 < size <= self.capacity, "Invalid prefix size")
        self.entries[key] = size
        self.entries.move_to_end(key)
        while sum(self.entries.values()) > self.capacity:
            self.entries.popitem(last=False)


def predict(item, now, pending, residents, costs):
    """A pending list holds (sequence, predicted service, actual start or None)."""
    predictions = []
    for lane, queue in enumerate(pending):
        wait = sum(max(0, ms - (now - start if start is not None else 0)) for _, ms, start in queue)
        warm = item.key in residents[lane].entries
        service = costs[lane][item.prefix, warm]
        predictions.append(dict(outstanding=len(queue), wait=wait, warm=warm, service=service))
    return predictions


def select(item, policy, estimates, now):
    if policy == "round_robin":
        return item.seq % 2
    if policy == "home":
        return item.owner
    require(policy in ("fewest", "remaining", "guard"), "Unknown router")

    def rank(h):
        e = estimates[h]
        score = e["outstanding"] if policy == "fewest" else e["wait"] + e["service"]
        return score, int(h != item.owner)

    lane = min(range(2), key=rank)
    if (
        policy == "guard"
        and estimates[lane]["outstanding"]
        and now - item.at + rank(lane)[0] > item.deadline
    ):
        return None
    return lane


def placement(item, policy, shock, estimates, now):
    if item.phase == "trigger":
        require(shock in SHOCKS, "Unknown intervention")
        return item.owner if shock == "clean" else 1 - item.owner
    return select(item, policy, estimates, now)


def choose_probe(warm, blocker, elapsed, size, costs):
    wait = max(0, costs[warm][blocker, False] - elapsed) if blocker else 0
    projected = [costs[h][size, h == warm] + (wait if h == warm else 0) for h in range(2)]
    return {
        "fewest": 1 - warm if blocker else 0,
        "home": warm,
        "remaining": min(range(2), key=projected.__getitem__),
    }
