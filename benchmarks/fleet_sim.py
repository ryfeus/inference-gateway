"""Local discrete-event model. Time is in milliseconds and capacity in bytes."""

import heapq
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from itertools import count
from math import inf

from fleet_calibration import CFG, need

MIB = 2**20


@dataclass(frozen=True)
class Offer:
    uid: str
    at: float
    model: str
    kind: str
    key: str
    tokens: int
    due: float = inf
    first_due: float = inf
    shared: int = 0
    output: int = 0
    correct: bool = True
    withdraw: float = inf

    @property
    def urgent(self):
        return self.kind in ("urgent", "routing", "interactive")

    @property
    def obj(self):
        # No incremental extension of frozen states. Only common causal blocks are reusable.
        return (self.model, self.key, self.shared if self.model == "gen" else self.tokens)


@dataclass
class Job:
    offer: Offer
    stage: str = "full"
    worker: int = -1
    start: float | None = None
    first: float | None = None
    finish: float | None = None
    status: str = "queued"
    hit: str = ""
    remaining: int = 0
    active_bytes: int = 0
    transfer: float = 0
    batch: int = 0
    steps: int = 0
    step_ms: float = 0
    delivered: bool = False

    @property
    def won(self):
        r = self.offer
        return (
            self.status == "ok"
            and r.correct
            and self.finish - r.at <= r.due
            and (self.first is None or self.first - r.at <= r.first_due)
        )


@dataclass
class Cache:
    limit: int
    items: OrderedDict = field(default_factory=OrderedDict)
    used: int = 0
    peak: int = 0
    evictions: int = 0

    def remove(self, key):
        self.used -= self.items.pop(key, 0)

    def put(self, key, size, protected=(), reserve=0):
        """Return displaced entries. An impossible reservation has no side effects."""
        required = self.used - self.items.get(key, 0) + size + reserve - self.limit
        victims = []
        for k, n in self.items.items():
            if required <= 0:
                break
            if k != key and k not in protected:
                victims.append((k, n))
                required -= n
        if required > 0:
            return None
        for k, _ in victims:
            self.remove(k)
        self.evictions += len(victims)
        self.remove(key)
        if size:
            self.items[key] = size
            self.used += size
        self.peak = max(self.peak, self.used + reserve)
        return victims


class Worker:
    def __init__(self, index, model, sim):
        self.index, self.model, self.sim = index, model, sim
        self.queue = []
        self.active = []
        self.prefill = None
        self.until = 0
        self.busy = False
        self.executing = 0
        self.stats = Counter()
        self.gpu = Cache(sim.limit(model))
        self.cpu = Cache(int(self.gpu.limit * sim.opt["host_multiple"]))

    def tier(self, obj):
        if obj in self.gpu.items:
            return "gpu"
        if obj in self.cpu.items:
            return "cpu"
        return "miss"

    def reserve(self, obj, extra=0, protect=()):
        running = self.active + ([self.prefill] if self.prefill else [])
        reserved = sum(j.active_bytes for j in running)
        pins = {j.offer.obj for j in running} | set(protect)
        victims = self.gpu.put(obj, self.sim.size(obj), pins, reserved + extra)
        if victims is None:
            return None
        self.cpu.remove(obj)
        write = 0
        for k, n in victims:
            if self.cpu.put(k, n) is not None:
                write += self.sim.fit.write_ms[k[0]] * n
        self.stats["offload_ms"] += write
        return write

    def backlog(self, now):
        return (
            max(0, self.until - now)
            + sum(self.sim.cost(j, self) for j in self.queue)
            + (
                (self.prefill.steps * self.prefill.step_ms if self.prefill else 0)
                + self.sim.decode_left(self.active)
            )
        )

    def submit(self, j, now):
        r = j.offer
        j.worker = self.index
        if r.model == "dec" and len(self.queue) >= self.sim.opt["queue_limit"]:
            self.sim.end(j, now, "rejected")
            return
        self.queue.append(j)
        self.stats["peak_queue"] = max(self.stats["peak_queue"], len(self.queue))
        if self.sim.opt["policy"] == "priority":
            self.queue.sort(key=lambda q: (not q.offer.urgent, q.offer.at))
        if r.model == "dec":
            cutoff = max(0, r.due - self.sim.opt.get("dispatch_margin_ms", 0))
            expiry = min(r.withdraw, cutoff)
            if expiry < inf:
                reason = "withdrawn" if r.withdraw <= cutoff else "expired"
                self.sim.event(r.at + expiry, self.expire, j, reason)

    def expire(self, now, j, reason):
        if j in self.queue:
            self.queue.remove(j)
            self.sim.end(j, now, reason)

    def run(self, now, duration, callback, *args):
        need(not self.busy and duration >= 0, "Overlapping or negative service")
        self.busy = True
        self.stats["busy_ms"] += duration
        self.until = now + duration
        self.sim.event(self.until, self.complete, callback, args)

    def complete(self, now, callback, args):
        self.busy = False
        self.executing = 0
        callback(now, *args)

    def switch(self, now, model):
        # GPU residency belongs to a single model. Drop stale CPU entries too.
        self.model = model
        for c in (self.gpu, self.cpu):
            c.items.clear()
            c.used = 0
        self.gpu.limit = self.sim.limit(model)
        self.cpu.limit = int(self.gpu.limit * self.sim.opt["host_multiple"])

    def tick(self, now):
        if self.busy:
            return
        if self.active or self.prefill:
            self.generation(now)
        elif self.queue:
            j = self.queue[0]
            if self.model != j.offer.model:
                self.stats["switches"] += 1
                self.run(now, self.sim.opt["switch_ms"], self.switch, j.offer.model)
            elif self.model == "gen":
                self.generation(now)
            else:
                self.decision(now)

    def generation(self, now):
        opt = self.sim.opt
        setup = 0
        while (
            self.queue
            and self.queue[0].offer.model == "gen"
            and not self.prefill
            and len(self.active) < opt["max_streams"]
        ):
            j = self.queue[0]
            r = j.offer
            decoding = j.stage == "decode"
            extra = (r.tokens + r.output - (0 if decoding else r.shared)) * self.sim.fit.kv_unit
            obj = r.obj if not decoding else ("gen", "", 0)
            tier = self.tier(obj)
            write = self.reserve(obj, extra)
            if write is None:
                if self.active:
                    break
                self.sim.end(self.queue.pop(0), now, "capacity")
                continue
            self.queue.pop(0)
            setup += write
            j.active_bytes = extra
            j.remaining = r.output - 1
            if decoding:
                self.active.append(j)
                continue
            j.start = now
            j.hit = tier
            if tier == "cpu":
                setup += self.restore(obj)
            matched = r.shared if tier != "miss" else 0
            j.steps = (r.tokens - matched + opt["step_tokens"] - 1) // opt["step_tokens"]
            j.step_ms = self.sim.fit.prefill[r.tokens, matched] / j.steps
            self.stats["prefill_ms"] += j.steps * j.step_ms * opt["scale"]
            self.prefill = j
        if self.prefill:
            # Each chunk advances all incumbent decoders by one shared step.
            duration = self.prefill.step_ms
        elif self.active:
            duration = self.sim.step(self.active)
        else:
            if self.queue:
                self.sim.event(now, self.sim.wake)
            return
        self.run(now, setup + duration * opt["scale"], self.step_done)

    def step_done(self, now):
        for j in self.active[:]:
            j.remaining -= 1
            if not j.remaining:
                self.active.remove(j)
                self.sim.end(j, now)
        if self.prefill:
            j = self.prefill
            j.steps -= 1
            if not j.steps:
                self.prefill = None
                j.first = now
                self.sim.replicate(self, j, now)
                if not j.remaining:
                    self.sim.end(j, now)
                elif j.stage == "prefill":
                    self.sim.forward(j, now, j.offer.tokens * self.sim.fit.kv_unit, "decode")
                else:
                    self.active.append(j)

    def restore(self, obj):
        ms = self.sim.fit.read_ms[obj[0]] * self.sim.size(obj)
        self.stats["restore_ms"] += ms
        return ms

    def decision(self, now):
        opt = self.sim.opt
        first = self.queue[0]
        r = first.offer
        if first.stage == "query" and not first.delivered and self.tier(r.obj) == "miss":
            # A predicted consumer hit may disappear before dispatch.
            self.queue.pop(0)
            first.stage = "encode"
            self.sim.route(first, now).submit(first, now)
            self.sim.event(now, self.sim.wake)
            return
        # Collect only compatible queries. A cold registration cannot join a batch.
        if r.kind != "cold" and first.stage != "encode" and now < r.at + opt["collect_ms"]:
            self.sim.event(r.at + opt["collect_ms"], self.sim.wake)
            return
        group = [first]
        if r.kind != "cold" and first.stage != "encode":
            for j in self.queue[1:]:
                if len(group) >= opt["decision_batch"]:
                    break
                o = j.offer
                if (
                    o.model == r.model
                    and o.kind != "cold"
                    and (not opt.get("match_priority") or o.urgent == r.urgent)
                    and o.tokens == r.tokens
                    and j.stage == first.stage
                    and (o.obj == r.obj or self.tier(o.obj) == "gpu")
                ):
                    group.append(j)
        unique = {j.offer.obj for j in group}
        tier = self.tier(r.obj)
        write = self.reserve(r.obj, protect=unique)
        if write is None:
            self.sim.end(self.queue.pop(0), now, "capacity")
            self.sim.event(now, self.sim.wake)
            return
        ms = write
        if tier == "miss" and not first.delivered:
            ms += self.sim.fit.encode(r.tokens) * opt["scale"]
            self.stats["encodes"] += 1
            self.stats["encode_ms"] += ms - write
        elif tier == "cpu" and not first.delivered:
            ms += self.restore(r.obj)
        if r.kind != "cold" and first.stage != "encode":
            query = self.sim.fit.query(r.tokens, len(group)) * opt["scale"]
            ms += query
            self.stats["question_ms"] += query
            self.stats["batches"] += 1
        for j in group:
            self.queue.remove(j)
            if j.start is None:
                j.start = now
                j.hit = tier if j.offer.obj == r.obj else "gpu"
            j.batch = len(group)
            self.gpu.items.move_to_end(j.offer.obj)
        self.executing = len(group)
        self.run(now, ms, self.decided, group)

    def decided(self, now, group):
        self.sim.replicate(self, group[0], now)
        for j in group:
            if j.stage == "encode" and j.offer.kind != "cold":
                self.sim.forward(j, now, self.sim.size(j.offer.obj), "query")
            else:
                self.sim.end(j, now)


class Simulation:
    def __init__(self, fit, models, **settings):
        self.fit = fit
        self.opt = {**CFG, "policy": "predicted", "scale": 1, "capacity": 1, **settings}
        self.workers = [Worker(i, m, self) for i, m in enumerate(models)]
        self.events = []
        self.serial = count()
        self.jobs = {}
        self.link = 0
        self.bytes = 0
        self.replicas = 0
        self.seen = Counter()
        self.copied = set()
        self.rotation = 0
        self.last = 0
        self.clock = 0
        self.split = self.opt.get("split", 0)
        need(0 <= self.split < len(models), "Invalid split")

    def limit(self, model):
        base = (
            self.opt["causal_slots"] * self.fit.kv_unit
            if model == "gen"
            else self.opt["frozen_mib"] * MIB
        )
        return int(self.opt["capacity"] * base)

    def size(self, obj):
        return obj[2] * (self.fit.kv_unit if obj[0] == "gen" else self.fit.state_unit)

    def event(self, t, func, *args):
        need(t >= self.clock and t < inf, "Invalid event time")
        heapq.heappush(self.events, (t, next(self.serial), func, args))

    @staticmethod
    def wake(now):
        pass

    def step(self, jobs):
        tokens = sum(j.offer.tokens + j.offer.output - j.remaining for j in jobs)
        return self.fit.step(len(jobs), tokens)

    def decode_left(self, active):
        return self.step(active) * max(j.remaining for j in active) if active else 0

    def cost(self, j, w):
        r = j.offer
        tier = w.tier(r.obj)
        ms = self.opt["switch_ms"] if r.model != w.model else 0
        if tier == "cpu":
            ms += self.fit.read_ms[r.model] * self.size(r.obj)
        if r.model == "gen":
            if j.stage != "decode":
                ms += self.fit.prefill[r.tokens, r.shared if tier != "miss" else 0]
            if j.stage != "prefill":
                ms += self.fit.step(1, r.tokens) * (r.output - 1)
        else:
            if tier == "miss" and not j.delivered:
                ms += self.fit.encode(r.tokens)
            if j.stage != "encode" and r.kind != "cold":
                ms += self.fit.query(r.tokens, 1)
        return ms

    def route(self, j, now):
        r = j.offer
        pool = self.workers
        policy = self.opt["policy"]
        if self.split:
            pool = pool[self.split :] if j.stage in ("decode", "query") else pool[: self.split]
        if k := self.opt.get("urgent_workers"):
            pool = pool[:k] if r.urgent else pool[k:]
        if self.opt.get("pinned"):
            pool = [w for w in pool if w.model == r.model]
        need(pool, "Empty placement pool")
        if policy == "round_robin":
            w = pool[self.rotation % len(pool)]
            self.rotation += 1
            return w

        def rank(w):
            outstanding = len(w.queue) + len(w.active) + int(w.prefill is not None) + w.executing
            if policy == "fewest":
                return outstanding, w.index
            work = w.backlog(now)
            if policy == "least_work":
                return work, w.index
            if policy == "locality":
                return ("gpu", "cpu", "miss").index(w.tier(r.obj)), work, w.index
            if policy == "priority":
                return (
                    sum(q.offer.urgent for q in w.queue) if r.urgent else 0,
                    (max(0, w.until - now) if r.urgent else work) + self.cost(j, w),
                    work,
                    w.index,
                )
            need(policy in ("predicted", "replicate"), "Unknown policy")
            return work + self.cost(j, w), w.index

        return min(pool, key=rank)

    def arrive(self, now, j):
        r = j.offer
        self.seen[r.obj] += 1
        if self.split:
            if r.model == "gen":
                j.stage = "prefill"
            elif r.kind != "cold":
                j.stage = "query"
                consumers = self.workers[self.split :]
                local = [w for w in consumers if w.tier(r.obj) != "miss"]
                if local:
                    min(local, key=lambda w: w.backlog(now)).submit(j, now)
                    return
                j.stage = "encode"
        self.route(j, now).submit(j, now)

    def send(self, now, size):
        self.bytes += size
        self.link = (
            max(self.link, now)
            + self.opt["link_latency_ms"]
            + size * 8 / (self.opt["link_gbps"] * 1e6)
        )
        self.last = max(self.last, self.link)
        return self.link

    def forward(self, j, now, size, stage):
        if j.offer.model == "dec" and now - j.offer.at >= min(j.offer.withdraw, j.offer.due):
            self.end(j, now, "withdrawn" if j.offer.withdraw <= j.offer.due else "timeout")
            return
        j.stage = stage
        finish = self.send(now, size)
        j.transfer += finish - now
        self.event(finish, self.receive, j)

    def receive(self, now, j):
        r = j.offer
        if r.model == "dec" and now - r.at >= min(r.withdraw, r.due):
            self.end(j, now, "withdrawn" if r.withdraw <= r.due else "timeout")
            return
        j.delivered = True
        self.route(j, now).submit(j, now)

    def replicate(self, src, j, now):
        obj = j.offer.obj
        if (
            self.opt["policy"] != "replicate"
            or not obj[2]
            or self.seen[obj] < 2
            or obj in self.copied
            or j.offer.kind == "cold"
        ):
            return
        targets = [
            w for w in self.workers if w.model == obj[0] and w is not src and w.tier(obj) == "miss"
        ]
        if targets:
            self.copied.add(obj)
            target = min(targets, key=lambda w: w.backlog(now))
            self.event(self.send(now, self.size(obj)), self.install, target, obj)

    def install(self, now, target, obj):
        if target.model != obj[0] or target.tier(obj) != "miss":
            return
        # Opportunistic replicas never displace active KV or delay a worker.
        used = sum(j.active_bytes for j in target.active)
        used += target.prefill.active_bytes if target.prefill else 0
        if self.size(obj) <= target.gpu.limit - target.gpu.used - used:
            target.gpu.put(obj, self.size(obj), reserve=used)
            self.replicas += 1

    def end(self, j, now, status="ok"):
        need(j.finish is None and now >= j.offer.at, "Invalid completion")
        if status == "ok" and j.offer.model == "dec":
            if now - j.offer.at >= j.offer.withdraw:
                status = "withdrawn"
            elif now - j.offer.at > j.offer.due:
                status = "timeout"
        j.status = status
        j.finish = now
        self.last = max(self.last, now)

    def run(self, offers, horizon=0, seed=()):
        for obj in seed:
            need(self.workers[0].reserve(obj) == 0, "Seed does not fit")
        for r in offers:
            need(r.uid not in self.jobs and r.at >= 0, "Duplicate or invalid arrival")
            need(
                r.model in ("gen", "dec")
                and r.tokens > 0
                and (r.model == "dec" or (r.output > 0 and 0 <= r.shared < r.tokens)),
                "Invalid shape",
            )
            j = Job(r)
            self.jobs[r.uid] = j
            self.event(r.at, self.arrive, j)
        while self.events:
            now = self.events[0][0]
            self.clock = now
            # Finish and release everything at a timestamp before choosing new work.
            while self.events and self.events[0][0] == now:
                t, _, func, args = heapq.heappop(self.events)
                func(t, *args)
            for w in self.workers:
                w.tick(now)
        need(all(j.finish is not None for j in self.jobs.values()), "Undrained jobs")
        need(all(not w.active and not w.queue and not w.busy for w in self.workers), "Busy worker")
        self.last = max(self.last, horizon)
        return self
