"""Bounded per-class admission and payload-free process counters."""

import asyncio
import math
import time
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass


@dataclass(frozen=True)
class Limit:
    active: int
    waiting: int
    queue_ms: float
    timeout_ms: float

    def __post_init__(self) -> None:
        if type(self.active) is not int or type(self.waiting) is not int:
            raise ValueError("Concurrency limits must be integers")
        if self.active < 1 or self.waiting < 0:
            raise ValueError("Invalid gateway capacity")
        if not all(math.isfinite(t) and t >= 0 for t in (self.queue_ms, self.timeout_ms)):
            raise ValueError("Invalid gateway timeout")


DEFAULTS = {
    "chat": Limit(4, 4, 5000, 120000),
    "decision": Limit(4, 4, 1000, 120000),
    "register": Limit(2, 2, 5000, 120000),
    "urgent": Limit(3, 3, 450, 30000),
    "query": Limit(6, 6, 950, 30000),
    "delete": Limit(2, 2, 1000, 5000),
}


class Full(Exception):
    pass


class QueueTimeout(Exception):
    pass


class Gate:
    def __init__(self, limit: Limit):
        self.limit = limit
        self.slots = asyncio.Semaphore(limit.active)
        self.waiting = 0
        self.active = 0
        self.outcomes: Counter[str] = Counter()
        self.queue_ms = 0.0
        self.elapsed_ms = 0.0

    @asynccontextmanager
    async def enter(self, queue_ms: float) -> AsyncIterator[None]:
        if self.slots.locked() and self.waiting >= self.limit.waiting:
            raise Full
        start = time.monotonic()
        self.waiting += 1
        try:
            if self.slots.locked():
                if queue_ms <= 0:
                    raise QueueTimeout
                async with asyncio.timeout(queue_ms / 1000):
                    await self.slots.acquire()
            else:
                await self.slots.acquire()
        except TimeoutError as exc:
            raise QueueTimeout from exc
        finally:
            self.waiting -= 1
            self.queue_ms += (time.monotonic() - start) * 1000
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1
            self.slots.release()

    def metrics(self) -> dict[str, object]:
        return dict(
            active=self.active,
            waiting=self.waiting,
            completed=sum(self.outcomes.values()),
            outcomes=dict(self.outcomes),
            queue_ms=self.queue_ms,
            elapsed_ms=self.elapsed_ms,
        )
