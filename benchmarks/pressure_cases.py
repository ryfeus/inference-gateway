"""Deterministic cases shared by the pressure, transfer and digest checks."""

import hashlib
import json
from pathlib import Path

from prefix_cache import tokens

CFG = json.loads(Path("experiments/cache-pressure.json").read_text())
CURRENT = ("off", "bf16", "fp8")
LEGACY = ("old-off", "old-native", "lmcache")
MODES = CURRENT + LEGACY
CODES = "ABCD"


def digest(ids):
    return hashlib.sha256(json.dumps(ids).encode()).hexdigest()


def trace():
    """One extra hot access per four regular accesses and one new key per eight."""
    serial = 0
    for phase, size in enumerate(CFG["working_sets"]):
        for sweep in range(CFG["sweeps"]):
            for key in range(size):
                yield phase, sweep, "set", key
                if key % 4 == 3:
                    yield phase, sweep, "hot", 0
                if key % 8 == 7:
                    serial += 1
                    yield phase, sweep, "cold", 1000 + serial


def labeled(encode, length, key, turn):
    label = CODES[(key * 7 + 1) % 4]
    lead = encode(f"<|im_start|>user\nRecord {key}. The access letter is {label}. Ignore filler.\n")
    tail = encode(
        f"\nQuery {turn}. Reply with the access letter only.<|im_end|>\n<|im_start|>assistant\n"
    )
    if len(lead) > length or len(tail) > 32:
        raise ValueError("Template exceeds fixed token budget")
    filler = encode(" note")
    if len(filler) != 1:
        raise ValueError("Expected one filler token")
    return lead + filler * (length - len(lead)), filler * (32 - len(tail)) + tail, label


def shapes():
    """Hold suffix 2 fixed. Match every companion across cached and full-pass arms."""
    batch = [tokens(4096, 0, i) for i in range(2, 6)]
    uneven = [ids[:n] for ids, n in zip(batch, [4112, 4100, 4104, 4108], strict=True)]
    yield "alone", batch[:1]
    yield "equal", batch
    yield "ragged", uneven
    yield "padded", [ids + [220] * (4112 - len(ids)) for ids in uneven]
    yield "reversed", list(reversed(batch))
    yield "mixed", [batch[0], *(tokens(4096, 9, i) for i in range(3, 6))]


def historical():
    for length, repeat in CFG["historical"]:
        yield f"{length}-{repeat}", [tokens(length, repeat, i) for i in range(2, 6)]
