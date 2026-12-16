"""Validate the Phase 8 raw receipts against Phase 7 and export the measured comparisons."""

import argparse
import itertools
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from decision_cases import CONFIG
from decision_report import load, quantile, write_table
from decision_trial import validate

MODES = (
    "full_independent",
    "native_joint",
    "gpu_serial",
    "gpu_joint",
    "gpu_batch",
    "cpu_serial",
    "cpu_joint",
    "cpu_batch",
)
LAYOUTS = ("same", "distinct", "unequal")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def answers(group):
    found = {}
    for row in group["rows"]:
        require(row["status"] == 200 and row["ms"] > 0, "Invalid successful receipt")
        result = row["result"]["answers"]
        require(bool(result) and found.keys().isdisjoint(result), "Duplicate or empty answer set")
        found.update(result)
    return found


def compare(current, reference):
    require(bool(reference) and current.keys() == reference.keys(), "Different question sets")
    top, exact, within, maximum = 0, 0, 0, 0.0
    for key, expected in reference.items():
        actual = current[key]
        p, q = actual["probabilities"], expected["probabilities"]
        validate(actual["choice"], p, q)
        validate(expected["choice"], q, q)
        diff = max(abs(v - q[k]) for k, v in p.items())
        top += actual["choice"] == expected["choice"]
        exact += p == q
        within += diff <= 0.0200000001
        maximum = max(maximum, diff)
    return dict(
        decisions=len(reference),
        same_top=top,
        exact_vector=exact,
        within_002=within,
        max_abs=round(maximum, 6),
    )


def performance(group, count):
    seconds = group["seconds"]
    require(math.isfinite(seconds) and seconds > 0, "Invalid group duration")
    times = [r["result"]["timing"] for r in group["rows"]]
    dispatches = {t["dispatch"]: t for t in times}
    memberships = Counter(t["dispatch"] for t in times)
    require(
        all(memberships[d] == t["batch_requests"] for d, t in dispatches.items()),
        "Incomplete dispatch membership",
    )
    unique = list(dispatches.values())
    profiled = "batch_rows" in unique[0]
    return dict(
        seconds=seconds,
        decisions_s=count / seconds,
        client_p50_ms=median(r["ms"] for r in group["rows"]),
        client_p95_ms=quantile([r["ms"] for r in group["rows"]], 0.95),
        queue_p50_ms=median(t["queue_ms"] for t in times),
        dispatches=len(unique),
        max_requests=max(memberships.values()),
        native_passes=sum(len(t["batch_rows"]) for t in unique) if profiled else None,
        max_native_rows=max((v for t in unique for v in t.get("batch_rows", [])), default=None),
        max_distinct_states=max(
            (t["distinct_states"] for t in unique if "distinct_states" in t), default=None
        ),
        **{
            k: sum(t[k] for t in unique) if k in unique[0] else None
            for k in ("question_ms", "readout_ms", "restore_ms", "transfer_bytes")
        },
    )


def primary(root, phase7, tables):
    profile = {
        (r["size"], r["questions"], r["reuse"]): r for r in load(phase7 / "profile.json")["records"]
    }
    for size, n, rep in itertools.product(CONFIG["state_tokens"], CONFIG["questions"], range(3)):
        r = load(root / f"primary-{size}-{n}-{rep}.json")
        ident = dict(state_tokens=size, questions=n, repeat=rep)
        require(r["shape"] == [size, n, 8, 1] and r["repeat"] == rep, "Wrong primary case")
        require(set(r["modes"]) == set(MODES), "Missing primary mode")
        old = load(phase7 / "decider" / f"grid-{size}-{n}-8-1.json")["rows"][0]
        require(
            old["digest"] == r["digest"] and old["gold"] == list(r["gold"].values()),
            "Phase 7 payload or expected labels changed",
        )
        groups = r["modes"]
        decoded = {mode: answers(g) for mode, g in groups.items()}
        require(
            len(r["gold"]) == n and r["gold"].keys() == decoded["native_joint"].keys(),
            "Wrong native question set",
        )
        for tier in ("gpu", "cpu"):
            reg = r["registrations"][tier]
            require(
                reg["status"] == "encoded" and reg["tier"] == tier, "Expected a cold registration"
            )
            tables["registrations"].append(
                dict(
                    **ident,
                    tier=tier,
                    rendered_tokens=reg["state_tokens"],
                    bytes=reg["bytes"],
                    client_ms=reg["client_ms"],
                    encode_ms=reg["timing"]["encode_ms"],
                    offload_ms=reg["timing"]["offload_ms"],
                )
            )
        for mode, current in decoded.items():
            scheduled_once = mode.endswith("_joint")
            require(
                len(groups[mode]["rows"]) == (1 if scheduled_once else n),
                "Unexpected number of independently submitted requests",
            )
            p = performance(groups[mode], n)
            correct = sum(current[k]["choice"] == v for k, v in r["gold"].items())
            tables["primary"].append(dict(**ident, mode=mode, correct=correct, **p))
            refs = {
                "full_independent": decoded["full_independent"],
                "native_joint": decoded["native_joint"],
            }
            if mode.startswith("cpu_"):
                refs["gpu_matched_method"] = decoded[mode.replace("cpu_", "gpu_")]
            for ref_name, expected in refs.items():
                score = compare(current, expected)
                # Serial and joint each have fixed per-dispatch shapes. Batched arrivals can split.
                if ref_name == "gpu_matched_method" and mode in {"cpu_joint", "cpu_serial"}:
                    require(
                        score["exact_vector"] == n and score["same_top"] == n,
                        f"Storage-tier replay differs at {ident}, {mode}",
                    )
                if ref_name == "full_independent":
                    for name, answer in current.items():
                        winner = answer["choice"]
                        previous = expected[name]["choice"]
                        if winner != previous:
                            base = expected[name]["probabilities"]
                            actual = answer["probabilities"]
                            tables["choice-changes"].append(
                                dict(
                                    **ident,
                                    mode=mode,
                                    question=name,
                                    gold=r["gold"][name],
                                    full_choice=previous,
                                    cached_choice=winner,
                                    full_margin=round(base[previous] - base[winner], 6),
                                    cached_margin=round(actual[winner] - actual[previous], 6),
                                )
                            )
                tables["equivalence"].append(dict(**ident, mode=mode, reference=ref_name, **score))
        for mode, native_reuse in (("native_joint", True), ("full_independent", False)):
            old_profile = profile[size, n, native_reuse or n == 1]
            tables["phase7-replay"].append(
                dict(
                    **ident,
                    mode=mode,
                    payload_sha256=r["digest"],
                    phase7_profile_s=old_profile["ms"] / 1000,
                    phase8_http_s=groups[mode]["seconds"],
                    **compare(decoded[mode], old_profile["answers"]),
                )
            )


def mixed(root, tables):
    for layout, size, rep in itertools.product(LAYOUTS, (1024, 4096), range(3)):
        r = load(root / f"mixed-{layout}-{size}-{rep}.json")
        ident = dict(layout=layout, state_tokens=size, repeat=rep)
        require((r["layout"], r["size"], r["repeat"]) == (layout, size, rep), "Wrong mixed case")
        require(set(r["modes"]) == {"single", "same", "mixed"}, "Missing batching mode")
        oracle = answers(r["reference"])
        require(len(oracle) == 8 and len(r["gold"]) == 8, "Missing mixed questions")
        for mode, g in r["modes"].items():
            current = answers(g)
            row = dict(**ident, mode=mode, **performance(g, 8), **compare(current, oracle))
            versus_single = compare(current, answers(r["modes"]["single"]))
            row.update(
                single_same_top=versus_single["same_top"],
                single_max_abs=versus_single["max_abs"],
                correct=sum(
                    current[f"ticket{i}"]["choice"] == v for i, v in enumerate(r["gold"], 1)
                ),
            )
            tables["mixed"].append(row)


def controls(root, tables, lifetime_archive):
    for policy, rep in itertools.product(("fifo", "cache-aware"), range(4)):
        r = load(root / f"schedule-{policy}-{rep}.json")
        require(
            (r["policy"], r["repeat"]) == (policy, rep)
            and len(set(r["offered"])) == len(r["jobs"]) == 10,
            "Incomplete scheduling round",
        )
        for offer, name in enumerate(r["offered"], 1):
            receipt = r["jobs"][name]
            require(
                receipt["status"] == (504 if name == "expires" else 200), "Unexpected job status"
            )
            t = receipt["result"].get("timing", {})
            tables["scheduling"].append(
                dict(
                    policy=policy,
                    repeat=rep,
                    job=name,
                    offer_position=offer,
                    kind="encode" if name.startswith("cold") else "question",
                    priority=0 if name == "urgent" else 1,
                    deadline_ms={"urgent": 15000, "expires": 50}.get(name, ""),
                    status=receipt["status"],
                    latency_ms=receipt["ms"],
                    queue_ms=t.get("queue_ms"),
                    service_ms=t.get("service_ms"),
                    dispatch=t.get("dispatch"),
                    blocker_ms=r["blocker"]["ms"],
                )
            )
    kv = {r["mutation"]: r for r in load(root / "kv-mutations.json")}
    mut = load(root / "mutations.json")
    require(
        {r["mutation"] for r in mut} == {"unchanged", "edit", "append", "prepend"}
        and len(mut) == 4,
        "Incomplete mutation controls",
    )
    for r in mut:
        name = r["mutation"]
        require(r["same_handle"] == (name == "unchanged"), "State identity error")
        k = kv["repeat" if name == "unchanged" else name]
        current, old, full = (r[m]["result"]["answers"] for m in ("current", "old", "full"))
        tables["mutations"].append(
            dict(
                mutation=name,
                same_handle=r["same_handle"],
                registration=r["status"],
                common_tokens=k["common_tokens"],
                original_tokens=k["original_tokens"],
                new_tokens=k["new_tokens"],
                elements=sum(x["elements"] for x in k["layers"]),
                changed=sum(x["changed"] for x in k["layers"]),
                max_kv_delta=max(x["max_abs"] for x in k["layers"]),
                fresh_vs_full_top=compare(current, full)["same_top"],
                fresh_vs_full_max_abs=compare(current, full)["max_abs"],
                stale_vs_full_top=compare(old, full)["same_top"],
                decisions=len(full),
                old_labels="/".join(v["choice"] for v in old.values()),
                fresh_labels="/".join(v["choice"] for v in current.values()),
            )
        )
    life = load(lifetime_archive / "lifecycle.json")
    require(
        all(
            life["whitespace"][k]
            for k in ("distinct_handles", "equal_tokens", "exact_cached", "exact_native")
        ),
        "Native whitespace rendering differs",
    )
    for k, expected in dict(
        cohort=8,
        encodings=1,
        handles=1,
        fresh_after_delete=True,
        evicted=404,
        deleted=404,
        pinned_status=200,
        pressure=503,
        expired=404,
    ).items():
        require(life[k] == expected, f"Lifecycle control failed: {k}")
    snapshot = life.pop("final")["cache"]
    require(snapshot["leases"] == snapshot["entries"] == snapshot["bytes"] == 0, "Leaked cache")
    return dict(**life, final_cache=snapshot)


def report(root, phase7, output, lifetime_archive=None):
    tables = defaultdict(list)
    for pattern, expected in (("primary-*", 48), ("mixed-*", 18), ("schedule-*", 8)):
        require(
            len(list(root.glob(pattern + ".json"))) == expected, "Unexpected number of " + pattern
        )
    primary(root, phase7, tables)
    mixed(root, tables)
    lifecycle = controls(root, tables, lifetime_archive or root)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_table(output, name, rows)
    (output / "lifecycle.json").write_text(json.dumps(lifecycle, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("phase7", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--lifecycle", type=Path, help="Archive of a separate lifecycle run")
    args = cli.parse_args()
    report(args.archive, args.phase7, args.output, args.lifecycle)
