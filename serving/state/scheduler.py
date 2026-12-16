"""Non-preemptive single-device scheduler with bounded admission and leases."""

import asyncio
import contextlib
import math
import time
from collections import Counter
from dataclasses import dataclass

from registry import Fault


@dataclass(eq=False)
class Job:
    kind: str
    value: object
    entry: object
    created: float
    deadline: float
    priority: int
    mode: str
    done: asyncio.Future
    cost: float
    expires: float
    rows: int
    timer: asyncio.TimerHandle | None = None


@dataclass
class Costs:
    # Milliseconds, replaceable with the local device's measured service anchors.
    query_ms: float = 50
    encode_ms_per_k: float = 200
    restore_ms_per_mib: float = 0.1

    def estimate(self, kind, length, tier, rows=1, tokens=0, candidates=0, size=0):
        if kind == "encode":
            return self.encode_ms_per_k * max(0.1, length / 1024)
        restore = self.restore_ms_per_mib * size / 2**20 if tier == "cpu" else 0
        return (
            self.query_ms
            * (1 + 0.25 * (rows - 1) + length / 32768 + tokens / 4096 + candidates / 256)
            + restore
        )


def copy_bytes(group):
    """Conservative temporary KV upper bound across the native sub-batches."""
    entries = {j.entry for j in group}
    restored = sum(e.size for e in entries if e.tier == "cpu")
    stacked = sum(j.rows * j.entry.size for j in group) if len(entries) > 1 else 0
    return restored + stacked


class Scheduler:
    def __init__(
        self,
        backend,
        registry,
        policy="fifo",
        window=0.004,
        max_queue=256,
        max_batch=16,
        bypass_limit=4,
        clock=time.monotonic,
        *,
        work_ms=None,
        reserve=0,
        copy_limit=512 * 2**20,
        adaptive=False,
        costs=None,
    ):
        if not 0 <= reserve < max_queue or min(window, copy_limit) < 0 or max_batch < 1:
            raise ValueError("Invalid dispatch capacity")
        self.backend = backend
        self.registry = registry
        self.policy = policy
        self.window = window
        self.max_queue = max_queue
        self.max_batch = max_batch
        self.bypass_limit = bypass_limit
        self.clock = clock
        self.work_ms = work_ms
        self.reserve = reserve
        self.copy_limit = copy_limit
        self.adaptive = adaptive
        self.costs = costs or Costs()
        self.pending = []
        self.wake = asyncio.Event()
        self.active = None
        self.sequence = 0
        self.bypasses = 0
        self.counts = Counter()
        self.stopping = False

    def admit(self, priority, cost):
        protected = self.reserve if priority else 0
        if self.stopping or len(self.pending) >= self.max_queue - protected:
            self.counts["queue_rejected"] += 1
            raise Fault(503, "Dispatch queue unavailable")
        if self.work_ms is not None:
            budget = self.work_ms * (1 - protected / self.max_queue)
            if sum(j.cost for j in self.pending) + cost > budget:
                self.counts["work_rejected"] += 1
                raise Fault(503, "Queued work budget exhausted")

    def enqueue(
        self,
        kind,
        value,
        entry=None,
        priority=1,
        timeout=None,
        mode="same",
        *,
        cost=None,
        expires=math.inf,
        rows=1,
    ):
        if cost is None:
            cost = self.costs.query_ms
        self.admit(priority, cost)
        now = self.clock()
        future = asyncio.get_running_loop().create_future()
        job = Job(
            kind,
            value,
            entry,
            now,
            math.inf if timeout is None else now + timeout,
            priority,
            mode,
            future,
            cost,
            expires,
            rows,
        )
        if kind == "query" and copy_bytes([job]) > self.copy_limit:
            self.counts["copy_rejected"] += 1
            raise Fault(503, "Temporary cache copy budget exhausted")
        if entry is not None:
            entry.users += 1
        self.pending.append(job)
        self.counts["peak_queue"] = max(self.counts["peak_queue"], len(self.pending))
        self.counts["peak_work_ms"] = max(
            self.counts["peak_work_ms"], sum(j.cost for j in self.pending)
        )
        self.wake.set()
        future.add_done_callback(lambda f: self.completed(job))
        cutoff = min(job.deadline, expires)
        if math.isfinite(cutoff):
            job.timer = asyncio.get_running_loop().call_later(
                max(0, cutoff - now), self.expire, job
            )
        return future

    def completed(self, job):
        if job.done.cancelled():
            self.expire(job)
        else:
            job.done.exception()

    def release(self, job):
        if job.timer:
            job.timer.cancel()
            job.timer = None
        if job.entry is not None:
            self.registry.release(job.entry)

    def expire(self, job):
        if job not in self.pending:
            return
        self.pending.remove(job)
        if job.done.cancelled():
            self.counts["queued_cancelled"] += 1
            if job.kind == "encode":
                self.registry.retire(job.entry, "abandoned")
        else:
            if job.expires <= job.deadline:
                self.counts["caller_expired"] += 1
                job.done.set_exception(Fault(504, "Caller timeout"))
            else:
                self.counts["deadline_expired"] += 1
                job.done.set_exception(Fault(504, "Deadline expired before dispatch"))
        self.release(job)
        self.wake.set()

    def preferred(self):
        favored = self.policy != "fifo" and self.bypasses < self.bypass_limit
        if not favored:
            return self.pending[0], False

        def rank(j):
            due = min(j.deadline, j.expires)
            if self.policy == "deadline":
                return (due, j.priority, j.created)
            return (j.priority, j.kind != "query", due, j.created)

        return min(self.pending, key=rank), True

    def select(self):
        now = self.clock()
        for job in self.pending[:]:
            if min(job.deadline, job.expires) <= now or job.done.cancelled():
                self.expire(job)
        if not self.pending:
            return []
        first = self.pending[0]
        leader, favored = self.preferred()
        self.pending.remove(leader)
        batch = [leader]
        if leader.kind == "query" and leader.mode != "single" and self.max_batch > 1:
            for job in self.pending[:]:
                compatible = (
                    job.kind == "query"
                    and job.mode == leader.mode
                    and job.priority == leader.priority
                    and job.entry.length == leader.entry.length
                    and (leader.mode in ("mixed", "bucket") or job.entry is leader.entry)
                    and copy_bytes(batch + [job]) <= self.copy_limit
                )
                if not compatible:
                    if not favored and leader.mode != "bucket":
                        break
                    continue
                self.pending.remove(job)
                batch.append(job)
                if len(batch) >= self.max_batch:
                    break
        self.bypasses = self.bypasses + 1 if first in self.pending else 0
        for job in batch:
            if job.timer:
                job.timer.cancel()
                job.timer = None
        return batch

    def delay(self):
        head, _ = self.preferred()
        if head.kind != "query" or head.mode == "single":
            return 0
        until = head.created + self.window
        if self.adaptive:
            if len(self.pending) >= min(4, self.max_batch):
                return 0
            until = min(until, *(min(j.deadline, j.expires) - j.cost / 1000 for j in self.pending))
        return max(0, until - self.clock())

    async def run(self):
        while True:
            self.registry.sweep()
            if not self.pending and self.stopping:
                return
            delay = self.delay() if self.pending else min(self.registry.ttl, 1)
            if delay > 0:
                self.wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), timeout=delay)
                continue
            group = self.select()
            if not group:
                continue
            await self.dispatch(group)

    async def dispatch(self, group):
        self.sequence += 1
        leader = group[0]
        self.active = leader.kind
        start = self.clock()
        try:
            if leader.kind == "encode":
                leader.entry.cache, measure = await asyncio.to_thread(
                    self.backend.encode, leader.value, leader.entry.tier
                )
                leader.entry.metrics = measure
                outputs = [{}]
                self.counts["encodings"] += 1
            elif leader.kind == "reference":
                outputs = [await asyncio.to_thread(self.backend.reference, *leader.value)]
                measure = {}
            else:
                outputs, measure = await asyncio.to_thread(self.backend.evaluate, group)
                self.counts["query_dispatches"] += 1
                measure["copy_bound_bytes"] = copy_bytes(group)
            end = self.clock()
            abandoned = 0
            for job, out in zip(group, outputs, strict=True):
                if job.done.cancelled() or end >= job.expires:
                    abandoned += 1
                    if not job.done.done():
                        job.done.set_exception(Fault(504, "Caller timeout"))
                    continue
                job.done.set_result(
                    dict(
                        **out,
                        timing=dict(
                            **measure,
                            dispatch=self.sequence,
                            batch_requests=len(group),
                            queue_ms=(start - job.created) * 1000,
                            service_ms=(end - start) * 1000,
                            estimated_ms=job.cost,
                        ),
                    )
                )
            if abandoned:
                self.counts["discarded"] += abandoned
                if abandoned == len(group):
                    self.counts["wasted_ms"] += (end - start) * 1000
        except Exception as exc:
            self.counts["worker_failures"] += 1
            if leader.kind == "encode":
                self.registry.retire(leader.entry, "encode_failures")
            for job in group:
                if not job.done.done():
                    job.done.set_exception(exc)
        finally:
            self.active = None
            for job in group:
                self.release(job)

    async def register(self, text, tier, priority=1, *, partition="direct"):
        ids = self.backend.state_ids(text)
        size = self.backend.state_bytes(len(ids))
        cost = self.costs.estimate("encode", len(ids), tier)
        e, new = self.registry.reserve(
            text, tier, len(ids), size, lambda: self.admit(priority, cost), partition=partition
        )
        hit = e.cache is not None
        e.waiters += 1
        try:
            if new:
                try:
                    e.ready = self.enqueue("encode", ids, e, priority=priority, cost=cost)
                except Exception:
                    self.registry.retire(e, "encode_admission_failures")
                    raise
            dispatch = await asyncio.shield(e.ready)
            if e.retired:
                raise Fault(404, "State retired during registration")
            return dict(
                state_id=e.handle,
                state_tokens=e.length,
                bytes=e.size,
                tier=tier,
                status="encoded" if new else "hit" if hit else "coalesced",
                timing={**dispatch["timing"], **e.metrics},
            )
        finally:
            e.waiters -= 1
            if not e.waiters and e.ready is not None and not e.ready.done():
                for job in self.pending[:]:
                    if job.done is e.ready:
                        e.ready.cancel()
                        self.expire(job)
            self.registry.release(e)

    async def decisions(
        self, handle, questions, priority, timeout, mode, caller_timeout=None, *, partition="direct"
    ):
        expires = math.inf if caller_timeout is None else self.clock() + caller_timeout
        entry = self.registry.get(handle, partition)
        rendered = self.backend.questions(questions, entry.length)
        tokens = sum(len(q.question_ids) for q in getattr(rendered, "questions", {}).values())
        candidates = sum(
            len(q.get("criteria", {})) for q in questions.values() if isinstance(q, dict)
        )
        cost = self.costs.estimate(
            "query", entry.length, entry.tier, len(questions), tokens, candidates, entry.size
        )
        future = self.enqueue(
            "query",
            rendered,
            entry,
            priority,
            timeout,
            mode,
            cost=cost,
            expires=expires,
            rows=len(questions),
        )
        if caller_timeout is None:
            return await future
        try:
            return await asyncio.wait_for(future, max(0, expires - self.clock()))
        except TimeoutError as exc:
            self.counts["caller_timeouts"] += 1
            raise Fault(504, "Caller timeout") from exc
