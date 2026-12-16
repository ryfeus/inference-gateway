"""Fixed open-loop arrivals from the held-out Phase 9C decision pairs."""

from trace_cases import DATA, TRACES, snapshot

# Phase length in milliseconds and fixed release offsets of the three pairs.
PHASES = {
    "low": (4000, (0, 1300, 2700)),
    "rising": (2100, (0, 650, 1300)),
    "peak": (850, (0, 180, 360)),
    "recovery": (4200, (0, 1450, 2900)),
}
COLD = {
    "low": [(500, 1024)],
    "rising": [(0, 1024), (740, 2048)],
    "peak": [(0, 4096), (60, 2048), (210, 1024)],
    "recovery": [(1700, 1024)],
}
POLICIES = {
    "fifo": dict(policy="fifo"),
    "priority": dict(policy="cache-aware"),
    "work": dict(policy="cache-aware", work_ms=650),
    "reserve": dict(policy="cache-aware", work_ms=650, reserve=3),
    "deadline": dict(policy="deadline", work_ms=650, reserve=3),
}
WINDOWS = {"0": 0, "1": 1, "4": 4, "8": 8, "adaptive": 8}
SHAPES = ("same", "mixed", "bucket")
LENGTHS = (1024, 4096, 8192, 16384)
WORKLOADS = ("handoff", "verification")
BUDGETS = (48, 128, 256)


def offers(workload):
    events = []
    offset = 0
    for phase, (duration, steps) in PHASES.items():
        for i, (at, length) in enumerate(COLD[phase]):
            events.append(
                dict(phase=phase, at=offset + at, kind="cold", name=f"{phase}-{i}", length=length)
            )
        for t in TRACES:
            if t["split"] != "heldout" or t["workload"] != workload:
                continue
            for i, stage in enumerate(t["stages"]):
                views = snapshot(t, i)
                for q in stage["questions"]:
                    family = q["family"]
                    target = DATA["deadlines_ms"][family]
                    events.append(
                        dict(
                            phase=phase,
                            at=offset + steps[i] + t["root_ms"],
                            kind="urgent" if target == 500 else "regular",
                            name=t["id"] + "-" + family,
                            deadline=target,
                            withdraw=q["withdraw_ms"],
                            acceptable=[q["gold"], *q["alternatives"]],
                            **views[family],
                        )
                    )
        offset += duration
    return sorted(events, key=lambda e: e["at"])
