"""Paired, deterministic Phase 14 inputs. Only chat templating and labels need the GPU image."""

import json
from pathlib import Path

from prefill_contention import payloads
from pressure_cases import digest, labeled
from scheduling import ids

ARMS = ("split", "balanced", "tuned", "fp8")
SHAPES = {
    "chat": (512, 256, "interactive"),
    "agent": (4096, 512, "interactive"),
    "document": (16384, 128, "background"),
    "long": (1024, 2048, "offline"),
}
LIMITS = json.loads(Path("experiments/overload.json").read_text())["classes"]
GROUPS = ("quality", "quiet", "solo", "burst", "primed", *SHAPES, "mixed", "seeded")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def cases(group, rep, tokenizer=None):
    def make(kind, prompt, n, at=0, **kw):
        return dict(
            kind=kind, prompt=prompt, sha=digest(prompt), size=len(prompt), output=n, at=at, **kw
        )

    if group == "quality":
        for i in range(36):
            if tokenizer is None:
                yield make("letter", [0] * 1056, 4, label="BADC"[i % 4])
                continue
            head, tail, label = labeled(
                lambda t: tokenizer.encode(t, add_special_tokens=False),
                1024,
                10000 + rep * 36 + i,
                i,
            )
            yield make("letter", head + tail, 4, label=label)
    elif group in ("quiet", "solo", "burst", "primed"):
        current, arrivals = payloads(0 if group == "solo" else 4, rep)
        for item in current:
            prompt = [0] * 112
            if tokenizer is not None:
                rendered = tokenizer.apply_chat_template(
                    item["messages"], tokenize=False, add_generation_prompt=True
                )
                prompt = tokenizer.encode(rendered, add_special_tokens=False)
            require(len(prompt) == 112, "Changed chat template")
            yield make("stream", prompt, 256)
        if group != "quiet":
            for item in arrivals:
                yield make("arrival", item["prompt"], 32)
    else:
        for stage, spacing in enumerate((2, 0.5, 0.125, 2)):
            start = (0, 8, 10, 10.5)[stage]
            for offset in range(4):
                kind = list(SHAPES)[(offset + rep + stage) % 4]
                if group in SHAPES and (kind != group or stage):
                    continue
                size, n, _ = SHAPES[kind]
                prefix = ids(f"split/{rep}/{kind}", 3 * size // 4)
                tail = ids(f"split/{rep}/{kind}/{stage}", size // 4)
                arrival = 0 if group in SHAPES else start + offset * spacing
                yield make(kind, prefix + tail, n, arrival)


def seeds(group, rows):
    if group == "primed":
        return [rows[-1]["prompt"][:-16] + [21111] * 16]
    if group == "seeded":
        return [r["prompt"][: 3 * r["size"] // 4] + [21111] * 16 for r in rows[:4]]
    return []


def check_rows(group, rep, records, release):
    expected = list(cases(group, rep))
    require(len(records) == len(expected), "Missing or duplicate offers")
    for i, (r, case) in enumerate(zip(records, expected, strict=True)):
        require(
            (r["seq"], r["kind"], r["size"], r["output"], r.get("label"))
            == (i, case["kind"], case["size"], case["output"], case.get("label")),
            "Offer mismatch",
        )
        if r["kind"] not in ("letter", "stream"):
            require(r["sha"] == case["sha"], "Mismatched token IDs")
        events = r["events"]
        require(
            events
            and sum(len(e["ids"]) for e in events) == r["output"]
            and all(e["ids"] for e in events),
            "Broken token stream",
        )
        times = [e["ms"] for e in events]
        require(
            0 <= times[0] <= times[-1] <= r["latency_ms"] and times == sorted(times),
            "Impossible clocks",
        )
        if r["kind"] == "stream":
            sent = sum(len(e["ids"]) for e in events if r["start_s"] + e["ms"] / 1000 <= release)
            require(24 <= sent < 256, "Premature or late release")
        elif r["kind"] == "arrival":
            require(r["start_s"] >= release, "Arrival before barrier")
        elif r["kind"] != "letter":
            require(r["start_s"] >= case["at"], "Premature arrival")
