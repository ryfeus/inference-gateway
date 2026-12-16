"""Loopback trials for native decisions and one-token-per-answer constrained generation."""

import argparse
import concurrent.futures
import json
import math
import random
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from decision_cases import (
    CODES,
    CONFIG,
    case,
    completion_prompt,
    control,
    corpus,
    dimensions,
    fingerprint,
)


def validate(choice, probs, keys):
    if choice not in keys or set(probs) != set(keys):
        raise ValueError("Incomplete or unknown candidate")
    if any(not math.isfinite(p) or not 0 <= p <= 1 for p in probs.values()):
        raise ValueError("Invalid candidate probability")
    if abs(sum(probs.values()) - 1) > len(keys) * 0.00005 + 1e-6:
        raise ValueError("Candidate probabilities do not sum to one")
    if probs[choice] + 0.00011 < max(probs.values()):
        raise ValueError("Chosen candidate disagrees with argmax")
    return [probs[k] for k in keys]


def encode(arm, payload, code_ids):
    if arm == "decider":
        return "/v1/systemone", payload
    keys = [len(q["criteria"]) for q in payload["questions"].values()]
    if len(set(keys)) != 1:
        raise ValueError("Constrained batch needs equal cardinality")
    ids = code_ids[: keys[0]]
    return "/v1/completions", dict(
        model="qwen",
        prompt=completion_prompt(payload),
        max_tokens=len(keys),
        temperature=0,
        allowed_token_ids=ids,
        logprob_token_ids=ids,
        logprobs=1,
        ignore_eos=True,
        return_tokens_as_token_ids=True,
    )


def decode(arm, payload, data, code_ids):
    questions = payload["questions"]
    if arm == "decider":
        answers = data["answers"]
        if set(answers) != set(questions):
            raise ValueError("Incomplete question set")
        answers = [answers[q] for q in questions]
        tokens = data["usage"]["input_tokens"]
    else:
        output = data["choices"][0]
        steps = output["logprobs"]["top_logprobs"]
        answers = []
        emitted_ids = [int(s.removeprefix("token_id:")) for s in output["logprobs"]["tokens"]]
        for q, emitted, scores in zip(questions.values(), emitted_ids, steps, strict=True):
            keys = list(q["criteria"])
            ids = code_ids[: len(keys)]
            logits = [scores[f"token_id:{n}"] for n in ids]
            if not all(math.isfinite(v) for v in logits):
                raise ValueError("Nonfinite candidate log probability")
            m = max(logits)
            weights = [math.exp(v - m) for v in logits]
            total = sum(weights)
            answers.append(
                {
                    "choice": keys[ids.index(emitted)],
                    "probabilities": dict(zip(keys, [w / total for w in weights], strict=True)),
                }
            )
        tokens = data["usage"]["prompt_tokens"]
    ordered = []
    for q, a in zip(questions.values(), answers, strict=True):
        keys = list(q["criteria"])
        ordered.append(
            dict(
                keys=keys,
                choice=a["choice"],
                probabilities=validate(a["choice"], a["probabilities"], keys),
            )
        )
    return ordered, tokens


def wave(arm, cases, code_ids):
    tasks = []
    for name, payload, gold in cases:
        endpoint, wire = encode(arm, payload, code_ids)
        req = urllib.request.Request(
            "http://127.0.0.1:8000" + endpoint,
            data=json.dumps(wire).encode(),
            headers={"Content-Type": "application/json"},
        )
        tasks.append((dict(id=name, digest=fingerprint(payload), gold=gold), payload, req))
    barrier = threading.Barrier(len(tasks) + 1)

    def invoke(task):
        row, payload, req = task
        barrier.wait()
        start = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=360) as resp:
                body = resp.read()
            row["latency_ms"] = (time.perf_counter() - start) * 1000
            row["answers"], row["input_tokens"] = decode(arm, payload, json.loads(body), code_ids)
        except (ValueError, IndexError, KeyError, TypeError, OSError) as err:
            row["error"] = str(err)
            if isinstance(err, urllib.error.HTTPError):
                row["error"] += " " + err.read().decode(errors="replace")[:500]
        row.setdefault("latency_ms", (time.perf_counter() - start) * 1000)
        return row

    with concurrent.futures.ThreadPoolExecutor(len(tasks)) as pool:
        futures = [pool.submit(invoke, t) for t in tasks]
        start = time.perf_counter()
        barrier.wait()
        rows = [f.result() for f in futures]
        elapsed = time.perf_counter() - start
    return dict(rows=rows, seconds=elapsed)


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n")
    temp.replace(path)


def projections(name, payload, gold):
    return [
        (f"{name}-{key}", {"state": payload["state"], "questions": {key: q}}, [answer])
        for (key, q), answer in zip(payload["questions"].items(), gold, strict=True)
    ]


def representation(out, tok, code_ids):
    shapes = [(size, n, 8, 4) for size in (1024, 16384) for n in (4, 16)]
    random.Random(CONFIG["seed"]).shuffle(shapes)
    for shape in shapes:
        for lane in range(shape[-1]):
            payload, gold = case(shape, lane, tok)
            base = "-".join(map(str, (*shape, lane)))
            parts = projections(base, payload, gold)
            order = ["joint", "split"] if lane % 2 == 0 else ["split", "joint"]
            record = dict(shape=shape, lane=lane, order=order)
            for mode in order:
                if mode == "joint":
                    record["joint"] = wave("qwen", [(base, payload, gold)], code_ids)
                else:
                    start = time.perf_counter()
                    record["split"] = [wave("qwen", [part], code_ids) for part in parts]
                    record["split_seconds"] = time.perf_counter() - start
            save(out / f"representation-{base}.json", record)
            print("Representation", base, flush=True)


def main():
    from tokenizers import Tokenizer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=["decider", "qwen"])
    parser.add_argument("out", type=Path)
    parser.add_argument("--split", action="store_true")
    args = parser.parse_args()
    if args.split and args.arm != "qwen":
        parser.error("The representation control requires Qwen")
    arm = args.arm
    out = args.out / arm
    out.mkdir()
    tok = Tokenizer.from_file("/models/decision/tokenizer.json")
    qtok = Tokenizer.from_file("/models/generation/tokenizer.json")
    parts = [qtok.encode(c, add_special_tokens=False).ids for c in CODES]
    assert all(len(ids) == 1 for ids in parts)
    code_ids = [p[0] for p in parts]
    assert len(set(code_ids)) == len(CODES)
    # Exercise both the 64-way output schema and multi-question wire format first.
    for shape in [(1024, 1, 2, 1), (1024, 4, 64, 1)]:
        warm = wave(arm, [("warmup", *case(shape, 0, tok))], code_ids)
        if "error" in warm["rows"][0]:
            raise RuntimeError(warm["rows"][0]["error"])
    if args.split:
        representation(out, tok, code_ids)
        return
    for n in (1, 2):
        obs = [
            wave(arm, [(f"control-{n}-{i}", *control(n))], code_ids)
            for i in range(CONFIG["control_repeats"])
        ]
        save(out / f"control-{n}.json", obs)
    quality = [wave(arm, [item], code_ids) for item in corpus()]
    save(out / "quality.json", quality)
    for clients in CONFIG["clients"]:
        shape = (1024, 4, 8, clients)
        repeats = []
        for repeat in range(3):
            cases = [
                (f"anchor-{clients}-{repeat}-{lane}", *case(shape, lane, tok))
                for lane in range(clients)
            ]
            repeats.append(wave(arm, cases, code_ids))
        save(out / f"anchor-{clients}.json", repeats)
    shapes = dimensions()
    random.Random(CONFIG["seed"]).shuffle(shapes)
    for i, shape in enumerate(shapes):
        group = "-".join(map(str, shape))
        obs = wave(
            arm,
            [(f"{group}-{lane}", *case(shape, lane, tok)) for lane in range(shape[-1])],
            code_ids,
        )
        save(out / f"grid-{group}.json", dict(shape=shape, **obs))
        if i % 8 == 0:
            print(arm, i + 1, "/", len(shapes), group, round(obs["seconds"], 2), flush=True)


if __name__ == "__main__":
    main()
