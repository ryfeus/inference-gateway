"""Paired Phase 17A offers. The raw Mooncake trace stays outside the checkout."""

import hashlib
import json
import random
import sys
from pathlib import Path

ARMS = ("off", "native", "refresh", "hold", "old-off", "old-native", "lmcache")
SEEDS = (1701, 1702, 1703)
TRACE_SHA = "48a2db1a13d3bc05e6330140c64f604ba366df20d3c9e128b5c35a01c1fa5f71"
KV_BYTES = 4841275392
LIMITS = json.loads(Path("experiments/overload.json").read_text())["classes"]


def digest(ids):
    return hashlib.sha256(json.dumps(ids).encode()).hexdigest()


def transform(source):
    if hashlib.sha256(source.read_bytes()).hexdigest() != TRACE_SHA:
        raise ValueError("Unexpected Mooncake revision")
    blocks = {}
    result = []
    with source.open() as f:
        for _ in range(27):
            item = json.loads(next(f))
            size = min(16384, item["input_length"])
            keys = item["hash_ids"][: (size + 511) // 512]
            if len(keys) * 512 < size or min(size, item["output_length"]) <= 0:
                raise ValueError("Invalid block or output count")
            result.append(
                dict(
                    at=item["timestamp"] / 1000,
                    size=size,
                    outputs=min(16, item["output_length"]),
                    blocks=[blocks.setdefault(key, len(blocks)) for key in keys],
                )
            )
    return result


def offer(name, at, role, ids, outputs, label=None):
    return dict(name=name, at=at, role=role, ids=ids, outputs=outputs, label=label)


def synthetic(encode, seed, length, refresh):
    key = seed * 10 + length // 1024

    def request(name, at, role, number, size, turn):
        label = "ABCD"[number % 4]
        lead = encode(
            f"<|im_start|>system\nRegistry {number}. Tool lookup() returns the access "
            f"letter {label}. Ignore filler and answer with this letter.\n"
        )
        tail = encode(
            f"\n<|im_end|>\n<|im_start|>user\nQuery {turn}. Return only the access letter."
            "<|im_end|>\n<|im_start|>assistant\n"
        )
        filler = encode(" note")
        if len(filler) != 1 or len(tail) > 32 or len(lead) > size:
            raise ValueError("Template length mismatch")
        prefix = lead + filler * (size - len(lead))
        return offer(
            name,
            at,
            role,
            prefix + filler * (32 - len(tail)) + tail,
            1 if role == "refresh" else 4,
            label,
        )

    rows = []
    for turn, (name, at) in enumerate(
        (("build", 0), ("warm", 2), ("low", 5), ("edge", 12), ("high", 19), ("again", 19.25))
    ):
        rows.append(request(name, at, "hot", key, length, turn))
    for stage, start, spacing, sizes in (
        ("low", 3, 2, [4]),
        ("edge", 6, 1.25, [8, 8, 8, 4]),
        ("high", 13, 0.75, [16, 8, 16, 8]),
    ):
        for i, size in enumerate(sizes):
            number = key * 100 + len(rows)
            rows.append(
                request(f"{stage}-{i}", start + i * spacing, "other", number, size * 1024, i)
            )
    if refresh:
        for i, at in enumerate((8, 14.25, 15.75)):
            rows.append(request(f"refresh-{i}", at, "refresh", key, length, 6 + i))
    return sorted(rows, key=lambda r: r["at"])


def replay(window, seed, refresh):
    blocks = {}
    hot = window[4]["blocks"][:12]
    rows = []
    for index, item in enumerate(window):
        ids = []
        for key in item["blocks"]:
            if key not in blocks:
                rng = random.Random(f"17a/{seed}/{key}")
                blocks[key] = rng.choices(range(1000, 9000), k=512)
            ids.extend(blocks[key])
        role = "hot" if item["blocks"][:12] == hot and item["size"] >= 6144 else "other"
        rows.append(offer(str(index), item["at"], role, ids[: item["size"]], item["outputs"]))
    if refresh:
        rows.append(offer("refresh", 1.5, "refresh", rows[4]["ids"][:6144] + [9001], 1))
    return sorted(rows, key=lambda r: r["at"])


def groups(encode, window, arm):
    for seed in SEEDS:
        for length in (2048, 4096, 8192):
            yield "synthetic", seed, length, synthetic(encode, seed, length, arm == "refresh")
        yield "public", seed, 6144, replay(window, seed, arm == "refresh")


def describe(row):
    ids = row["ids"]
    return {**{k: v for k, v in row.items() if k != "ids"}, "prompt": len(ids), "sha": digest(ids)}


if __name__ == "__main__":
    window = transform(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(window) + "\n")
    print(len(window), digest(window))
