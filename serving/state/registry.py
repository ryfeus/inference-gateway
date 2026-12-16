"""Process-local immutable state handles. All registry operations run on one asyncio loop."""

import asyncio
import hashlib
import json
import secrets
import time
from collections import Counter
from dataclasses import dataclass, field


class Fault(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass(eq=False)
class Entry:
    key: str
    tier: str
    length: int
    size: int
    handle: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    users: int = 0
    touched: float = 0
    retired: bool = False
    cache: object = None
    ready: asyncio.Future | None = None
    metrics: dict = field(default_factory=dict)
    waiters: int = 0
    partition: str = "direct"


class Registry:
    def __init__(self, namespace, byte_limit, slots, ttl, clock=time.monotonic, *, cpu_limit=None):
        self.namespace = namespace
        self.byte_limit = byte_limit
        self.slots = slots
        self.cpu_limit = cpu_limit
        self.ttl = ttl
        self.clock = clock
        self.entries = {}
        self.by_key = {}
        self.counts = Counter()

    def retire(self, entry, reason):
        if not entry.retired:
            entry.retired = True
            self.by_key.pop(entry.key)
            self.counts[reason] += 1
        if not entry.users:
            del self.entries[entry.handle]
            entry.cache = None

    def sweep(self):
        now = self.clock()
        for e in list(self.entries.values()):
            if not e.users and now - e.touched >= self.ttl:
                self.retire(e, "expired")

    def reserve(self, text, tier, length, size, admit=None, *, partition="direct"):
        self.sweep()
        key = hashlib.sha256(
            json.dumps([self.namespace, partition, tier, text], ensure_ascii=False).encode()
        ).hexdigest()
        if e := self.by_key.get(key):
            self.counts["hits" if e.cache is not None else "coalesced"] += 1
            e.users += 1
            return e, False
        if admit is not None:
            admit()
        limit = self.cpu_limit if tier == "cpu" and self.cpu_limit is not None else self.byte_limit
        if size > limit:
            raise Fault(413, "State exceeds the resident cache budget")
        # Select victims before mutating the store. A failed reservation preserves idle entries.
        count = len(self.entries)
        eligible = [e for e in self.entries.values() if self.cpu_limit is None or e.tier == tier]
        used = sum(e.size for e in eligible)
        victims = []
        for e in sorted(eligible, key=lambda x: x.touched):
            if used + size <= limit:
                break
            if not e.users:
                victims.append(e)
                used -= e.size
        if count - len(victims) >= self.slots:
            idle = [e for e in self.entries.values() if not e.users and e not in victims]
            if idle:
                victims.append(min(idle, key=lambda e: e.touched))
        if count - len(victims) >= self.slots or used + size > limit:
            raise Fault(503, "Cache capacity is pinned")
        for e in victims:
            self.retire(e, "evictions")
        e = Entry(key, tier, length, size, users=1, touched=self.clock(), partition=partition)
        self.entries[e.handle] = self.by_key[key] = e
        self.counts["misses"] += 1
        return e, True

    def get(self, handle, partition="direct"):
        self.sweep()
        e = self.entries.get(handle)
        if e is None or e.partition != partition or e.retired or e.cache is None:
            raise Fault(404, "Unknown state")
        return e

    def release(self, e):
        assert e.users > 0
        e.users -= 1
        e.touched = self.clock()
        if e.retired and not e.users:
            self.retire(e, "released")

    def snapshot(self):
        self.sweep()
        return dict(
            entries=len(self.entries),
            bytes=sum(e.size for e in self.entries.values()),
            leases=sum(e.users for e in self.entries.values()),
            **{
                f"{tier}_{label}_bytes": sum(
                    e.size
                    for e in self.entries.values()
                    if e.tier == tier and (e.cache is None) == reserved
                )
                for tier in ("gpu", "cpu")
                for label, reserved in (("resident", False), ("reserved", True))
            },
            **self.counts,
        )
