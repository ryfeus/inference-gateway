"""Controlled variants of the Phase 8.6 FIFO trace. Only the peak 4K encode moves."""

from contextlib import contextmanager
from contextvars import ContextVar

from dispatch_cases import WORKLOADS, offers

SHIFTS = {"tie": 0, "early": -15, "late": 15, "omit": None}
REPEATS = 3
OFFSETS = (5, 15, 30)
_offset = ContextVar("offset_ms", default=15)


@contextmanager
def registration_offset(ms):
    """Scope Phase 22 schedules to one host without changing the Phase 13 baseline."""
    if ms not in OFFSETS:
        raise ValueError("Unexpected registration offset")
    token = _offset.set(ms)
    try:
        yield
    finally:
        _offset.reset(token)


def key(event):
    return event["phase"] + "/" + event["name"]


def schedule(workload, condition):
    events = offers(workload)
    (peak,) = [e for e in events if e["name"] == "peak-0"]
    if peak["length"] != 4096 or peak["at"] != 6100:
        raise ValueError("Unexpected peak registration")
    shift = SHIFTS[condition]
    if shift is None:
        events.remove(peak)
    else:
        peak["at"] += shift * _offset.get() // 15
    return sorted(events, key=lambda e: e["at"])


def trials():
    conditions = list(SHIFTS)
    for rep in range(REPEATS):
        for offset in range(len(conditions)):
            for workload in WORKLOADS[:: 1 if (rep + offset) % 2 == 0 else -1]:
                yield workload, conditions[(offset + rep) % len(conditions)], rep
