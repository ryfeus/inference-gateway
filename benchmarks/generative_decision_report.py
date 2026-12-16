"""Reduce Phase 9A's five matched raw archives and Phase 7 representation control."""

import argparse
import math
from collections import Counter
from itertools import accumulate
from pathlib import Path

from context_report import controls, load, max_delta, records, summarize_sessions
from decision_cases import CODES
from decision_report import write_table
from decision_trial import validate

MODELS = ("qwen3", "qwen35")


def check_metadata(off, on, model, revision):
    for meta, mode in ((off, "off"), (on, "on")):
        if (meta["model"], meta["revision"], meta["cache"]) != (model, revision, mode):
            raise ValueError("Unexpected model identity or cache mode")
        if len(meta["codes"]) != len(CODES) or len(set(meta["codes"])) != len(CODES):
            raise ValueError("Invalid candidate code map")
    for key in ("tokenizer_sha256", "codes", "versions", "config_sha256", "fixture_sha256"):
        if off[key] != on[key]:
            raise ValueError(f"Changed {key} across cache modes")


def agent_outcomes(groups):
    inputs, prompts, within_model = {}, {}, {}
    by_id = {}
    for g in groups:
        for r in g["rows"]:
            key = (g["policy"], r["id"])
            if inputs.setdefault(key, r["digest"]) != r["digest"]:
                raise ValueError("Agent payload changed across treatments")
            if g["mode"] in ("off", "on") and "answer" in r:
                if prompts.setdefault(key, r["prompt_sha256"]) != r["prompt_sha256"]:
                    raise ValueError("Rendered Qwen prompt changed")
                tokens = (g["model"], *key)
                if within_model.setdefault(tokens, r["prompt_tokens"]) != r["prompt_tokens"]:
                    raise ValueError("Token count changed within a model")
            by_id[g["model"], g["repeat"], g["policy"], g["mode"], r["id"]] = r
    result = []
    for (model, rep, policy, mode, ident), r in sorted(by_id.items()):
        a = r.get("answer")
        base = "off" if model in MODELS else "fresh"
        reference = by_id[model, rep, policy, base, ident].get("answer")
        ok = bool(a and a["choice"] == r["gold"])
        result.append(
            dict(
                model=model,
                policy=policy,
                mode=mode,
                repeat=rep,
                id=ident,
                version=r["version"],
                family=r["family"],
                gold=r["gold"],
                choice=a["choice"] if a else "",
                correct=int(ok),
                on_time_correct=int(ok and r["latency_ms"] <= r["slo_ms"]),
                latency_ms=r["latency_ms"],
                slo_ms=r["slo_ms"],
                evidence_recall=r["evidence_recall"],
                payload_sha256=r["digest"],
                prompt_tokens=r.get("prompt_tokens"),
                cached_tokens=r.get("cached_tokens"),
                registration_ms=r.get("registration", {}).get("client_ms"),
                uncached_choice=reference["choice"] if reference else "",
                max_delta_vs_uncached=max_delta(a, reference),
            )
        )
    return result


def native_answer(row, name, keys):
    if row["status"] != 200 or not row["ms"] > 0:
        raise ValueError("Failed historical native decision")
    a = row["result"]["answers"][name]
    validate(a["choice"], a["probabilities"], keys)
    return a["choice"]


def dispatch_widths(receipts, mode):
    timings = [r["result"]["timing"] for r in receipts]
    widths = Counter(t["dispatch"] for t in timings)
    for timing in timings:
        width = widths[timing["dispatch"]]
        if timing["batch_requests"] != width:
            raise ValueError("Reported and observed dispatch widths differ")
        if mode in ("single", "serial", "joint") and width != 1:
            raise ValueError("Unexpected parallel native dispatch")
        if mode in ("mixed", "same", "serial"):
            expected = width if mode == "mixed" else 1
            if timing["distinct_states"] != expected:
                raise ValueError("Unexpected number of distinct states in native dispatch")
    return widths


def timings(
    model,
    mode,
    size,
    n,
    lane,
    choices,
    gold,
    seconds,
    registration_ms=0,
    dispatches=None,
    max_states=None,
):
    if not math.isfinite(seconds) or seconds <= 0 or registration_ms < 0:
        raise ValueError("Invalid historical service time")
    return dict(
        model=model,
        mode=mode,
        state_tokens=size,
        questions=n,
        lane=lane,
        offered=len(gold),
        correct=sum(a == b for a, b in zip(choices, gold, strict=True)),
        service_s=seconds,
        registration_ms=registration_ms,
        cold_inclusive_s=seconds + registration_ms / 1000,
        dispatches=dispatches,
        max_distinct_states=max_states,
    )


def qwen_ticket_rows(folders, native, prior_split, size, n, lane):
    names = list(native["gold"])
    gold = list(native["gold"].values())
    keys = native["candidates"]
    rows = []
    prompt_hashes = {}
    for (model, mode), folder in folders.items():
        q = load(folder / f"control-{size}-{n}-{lane}.json")
        if q["digest"] != native["digest"] or len(q["rows"]) != n:
            raise ValueError("Historical Qwen state changed")
        for idx, (r, h) in enumerate(zip(q["rows"], prior_split, strict=True)):
            former = h["rows"][0]
            if (
                r["digest"] != former["digest"]
                or r["gold"] != gold[idx]
                or r["answer"]["keys"] != keys[names[idx]]
                or prompt_hashes.setdefault(idx, r["prompt_sha256"]) != r["prompt_sha256"]
            ):
                raise ValueError("Historical Qwen question changed")
            if not 0 <= r["cached_tokens"] <= r["prompt_tokens"]:
                raise ValueError("Invalid historical cache count")
            a = r["answer"]
            validate(
                a["choice"],
                dict(zip(a["keys"], a["probabilities"], strict=True)),
                a["keys"],
            )
        rows.append(
            timings(
                model,
                mode,
                size,
                n,
                lane,
                [r["answer"]["choice"] for r in q["rows"]],
                gold,
                q["seconds"],
            )
        )
    return rows


def native_ticket_rows(native, size, n, lane):
    names = list(native["gold"])
    gold = list(native["gold"].values())
    keys = native["candidates"]
    registration = native["registration"]["client_ms"]
    rows = []
    for mode in ("single", "joint", "serial", "same"):
        g = native["modes"][mode]
        receipts = g["rows"]
        if len(receipts) != (1 if mode == "joint" else n):
            raise ValueError("Incomplete native historical replies")
        choices = [
            native_answer(receipts[0 if mode == "joint" else i], k, keys[k])
            for i, k in enumerate(names)
        ]
        dispatched = dispatch_widths(receipts, mode)
        rows.append(
            timings(
                "decider",
                mode,
                size,
                n,
                lane,
                choices,
                gold,
                g["seconds"],
                registration if mode in ("serial", "same") else 0,
                len(dispatched),
            )
        )
    return rows


def within_model_pairs(model, mode, size, lane, names, answers, reference, gold):
    for name, answer, baseline in zip(names, answers, reference, strict=True):
        probs = answer["probabilities"]
        other = baseline["probabilities"]
        if isinstance(probs, dict):
            if set(probs) != set(other):
                raise ValueError("Changed native candidate set")
            pairs = ((p, other[k]) for k, p in probs.items())
        else:
            if answer["keys"] != baseline["keys"]:
                raise ValueError("Changed code order")
            pairs = zip(probs, other, strict=True)
        yield dict(
            model=model,
            mode=mode,
            state_tokens=size,
            questions=len(names),
            lane=lane,
            question=name,
            gold=gold[name],
            choice=answer["choice"],
            fresh_single_choice=baseline["choice"],
            max_delta_vs_fresh_single=max(abs(x - y) for x, y in pairs),
        )


def compare_ticket_answers(native, mixed, folders, size, n, lane):
    names = list(native["gold"])
    modes = native["modes"]
    fresh = [r["result"]["answers"][k] for k, r in zip(names, modes["single"]["rows"], strict=True)]
    for mode in ("joint", "serial", "same", "mixed"):
        if mode == "mixed":
            receipts = [wave["rows"][lane] for wave in mixed["waves"]]
        elif mode == "joint":
            receipts = modes[mode]["rows"] * n
        else:
            receipts = modes[mode]["rows"]
        answers = [r["result"]["answers"][k] for k, r in zip(names, receipts, strict=True)]
        yield from within_model_pairs(
            "decider", mode, size, lane, names, answers, fresh, native["gold"]
        )
    for model in MODELS:
        name = f"control-{size}-{n}-{lane}.json"
        off, on = (
            [r["answer"] for r in load(folders[model, m] / name)["rows"]] for m in ("off", "on")
        )
        yield from within_model_pairs(model, "on", size, lane, names, on, off, native["gold"])


def registration_crossover(native, size, n, lane):
    modes = native["modes"]
    setup = native["registration"]["client_ms"]
    fresh = list(accumulate(r["ms"] for r in modes["single"]["rows"]))
    registered = list(accumulate((r["ms"] for r in modes["serial"]["rows"]), initial=setup))[1:]
    savings = [a - b for a, b in zip(fresh, registered, strict=True)]
    return dict(
        state_tokens=size,
        questions=n,
        lane=lane,
        registration_ms=setup,
        first_fresh_ms=fresh[0],
        first_cold_registered_ms=registered[0],
        first_sustained_cumulative_advantage=next(
            (i + 1 for i in range(n) if min(savings[i:]) > 0), None
        ),
        fresh_cumulative_ms=fresh[-1],
        registered_cumulative_ms=registered[-1],
    )


def ticket_tables(root, phase7, folders):
    rows, comparisons, native_crossover = [], [], []
    for size in (1024, 16384):
        for n in (4, 16):
            native_root = root / "decider" / "decider-controls"
            mixed = load(native_root / f"mixed-{size}-{n}.json")
            labels, keys_by_lane, registrations = [], [], []
            for lane in range(4):
                name = f"control-{size}-{n}-{lane}.json"
                native = load(native_root / name)
                prior = load(phase7 / f"representation-{size}-{n}-8-4-{lane}.json")
                old = prior["joint"]["rows"][0]
                gold = list(native["gold"].values())
                names = list(native["gold"])
                keys = native["candidates"]
                if (
                    native["digest"] != old["digest"]
                    or mixed["digests"][lane] != old["digest"]
                    or old["gold"] != gold
                    or len(names) != n
                ):
                    raise ValueError("Historical ticket identity changed")
                labels.append(gold)
                keys_by_lane.append(keys)
                registration = native["registration"]["client_ms"]
                registrations.append(registration)
                old_order = [r["keys"] for r in old["answers"]]
                if [keys[k] for k in names] != old_order:
                    raise ValueError("Historical joint candidate order changed")
                rows.append(
                    timings(
                        "qwen3",
                        "joint-phase7",
                        size,
                        n,
                        lane,
                        [r["choice"] for r in old["answers"]],
                        gold,
                        prior["joint"]["seconds"],
                    )
                )
                rows.extend(qwen_ticket_rows(folders, native, prior["split"], size, n, lane))
                rows.extend(native_ticket_rows(native, size, n, lane))
                comparisons.extend(compare_ticket_answers(native, mixed, folders, size, n, lane))
                native_crossover.append(registration_crossover(native, size, n, lane))
            if not math.isclose(mixed["registration_client_ms"], sum(registrations)):
                raise ValueError("Mixed registration accounting changed")
            mixed_choices, mixed_gold, dispatches, widths = [], [], set(), []
            for i, (k, wave) in enumerate(zip(names, mixed["waves"], strict=True)):
                if len(wave["rows"]) != 4:
                    raise ValueError("Incomplete four-state wave")
                dispatches.update(dispatch_widths(wave["rows"], "mixed"))
                for lane, receipt in enumerate(wave["rows"]):
                    mixed_choices.append(native_answer(receipt, k, keys_by_lane[lane][k]))
                    mixed_gold.append(labels[lane][i])
                    timing = receipt["result"]["timing"]
                    widths.append(timing["distinct_states"])
            rows.append(
                timings(
                    "decider",
                    "mixed",
                    size,
                    n,
                    "four lanes",
                    mixed_choices,
                    mixed_gold,
                    sum(w["seconds"] for w in mixed["waves"]),
                    sum(registrations),
                    len(dispatches),
                    max(widths),
                )
            )
    return rows, comparisons, native_crossover


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "archives", type=Path, help="five arm directories containing collected out files"
    )
    parser.add_argument("phase7_qwen", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    groups = records(args.archives / "decider" / "context-decider", "decider")
    for g in groups:
        g["model"] = "decider"
    folders = {}
    crossover = []
    revisions = dict(
        line.split("=", 1) for line in Path("serving/models.env").read_text().splitlines() if line
    )
    for model in MODELS:
        for mode in ("off", "on"):
            folder = args.archives / f"{model}-{mode}" / f"context-{mode}"
            folders[model, mode] = folder
            current = records(folder, mode, phase9a=True)
            for g in current:
                g["model"] = model
            groups.extend(current)
        off, on = (folders[model, m] for m in ("off", "on"))
        revision = (
            revisions["GEN_REV"]
            if model == "qwen3"
            else load(Path("experiments/knowledge.json"))["hybrid_revision"]
        )
        check_metadata(load(off / "metadata.json"), load(on / "metadata.json"), model, revision)
        crossover.extend(dict(model=model, **r) for r in controls(off, on, args.phase7_qwen))
    outcomes = agent_outcomes(groups)
    tickets, ticket_pairs, native_crossover = ticket_tables(
        args.archives, args.phase7_qwen, folders
    )
    for name, rows in [
        ("tickets", tickets),
        ("ticket-pairs", ticket_pairs),
        ("registration-crossover", native_crossover),
        ("prefix-crossover", crossover),
        ("decisions", outcomes),
    ]:
        write_table(args.output, name, rows)
    for name, fields in (
        ("policies", ["model", "policy", "mode"]),
        ("repeats", ["model", "policy", "mode", "repeat"]),
        ("families", ["model", "policy", "mode", "family"]),
    ):
        write_table(args.output, name, summarize_sessions(groups, fields))


if __name__ == "__main__":
    main()
