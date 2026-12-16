"""Phase 8.5 paired session replay and Phase 9A single-question controls."""

import argparse
import hashlib
import json
import os
import random
import time
import urllib.error
import urllib.request
from itertools import groupby
from pathlib import Path

from decision_cases import CODES, agent_cases, case, fingerprint
from decision_context import POLICIES, build
from decision_trial import decode, encode, projections, save, validate
from state_trial import URL, delete, handle, query, ref, register, warm

FIXTURE = Path("experiments/agent-decisions-v1.json")
SETTINGS = json.loads(FIXTURE.read_text())
ANCHORS = Path("experiments/decision-context-anchors.json")


def qwen(payload, codes, mode):
    endpoint, wire = encode("qwen", payload, codes)
    req = urllib.request.Request(
        URL + endpoint, data=json.dumps(wire).encode(), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.load(resp)
    answers, tokens = decode("qwen", payload, data, codes)
    cached = (data["usage"].get("prompt_tokens_details") or {}).get("cached_tokens")
    if not isinstance(cached, int) or not 0 <= cached <= tokens or (mode == "off" and cached):
        raise ValueError(f"Invalid native cached_tokens for {mode}: {cached}")
    return answers[0], dict(
        prompt_tokens=tokens,
        cached_tokens=cached,
        prompt_sha256=hashlib.sha256(wire["prompt"].encode()).hexdigest(),
    )


def reset_prefix():
    request = urllib.request.Request(URL + "/reset_prefix_cache", method="POST")
    with urllib.request.urlopen(request, timeout=30) as resp:
        if not 200 <= resp.status < 300:
            raise RuntimeError("Prefix reset failed")


def one_trace(steps, policy, mode, tok, codes):
    if mode == "on":
        reset_prefix()
    handles = {}
    rows = []
    start = time.perf_counter()
    try:
        for step in steps:
            offered = time.perf_counter()
            payload, ids = build(step, policy, tok, SETTINGS)
            built = time.perf_counter()
            state, questions = payload["state"], payload["questions"]
            row = dict(
                id=step["id"],
                gold=step["gold"],
                slo_ms=step["slo_ms"],
                evidence=ids,
                build_ms=(built - offered) * 1000,
            )
            try:
                if mode in ("on", "off"):
                    answer, usage = qwen(payload, codes, mode)
                    row.update(usage)
                else:
                    if mode == "registered":
                        if state not in handles:
                            r = register(state)
                            handles[state] = handle(r)
                            row["registration"] = {
                                k: v for k, v in r["result"].items() if k != "state_id"
                            }
                            row["registration"]["client_ms"] = r["ms"]
                        result = query(handles[state], questions)
                    else:
                        result = ref(state, questions, False)
                    a = result["result"]["answers"]["action"]
                    keys = list(step["criteria"])
                    answer = dict(
                        keys=keys,
                        choice=a["choice"],
                        probabilities=validate(a["choice"], a["probabilities"], keys),
                    )
                    row["timing"] = result["result"]["timing"]
                row["answer"] = answer
            except (ValueError, KeyError, RuntimeError, OSError) as err:
                row["error"] = str(err)
            row["latency_ms"] = (time.perf_counter() - offered) * 1000
            row["offset_ms"] = (offered - start) * 1000
            rows.append(row)
    finally:
        for h in handles.values():
            delete(h)
    elapsed = time.perf_counter() - start
    # Untimed instrumentation. Include handle cleanup and both offers in session elapsed time.
    for step, row in zip(steps, rows, strict=True):
        payload, _ = build(step, policy, tok, SETTINGS)
        row["digest"] = fingerprint(payload)
        row["raw_state_tokens"] = len(tok.encode(payload["state"], add_special_tokens=False).ids)
        instructions = payload["questions"]["action"]["instructions"]
        row["instruction_tokens"] = len(tok.encode(instructions, add_special_tokens=False).ids)
    return dict(trace=steps[0]["trace"], policy=policy, mode=mode, seconds=elapsed, rows=rows)


def historical(out, mode, tok, codes):
    if mode == "decider":
        rows = []
        for expected in json.loads(ANCHORS.read_text()):
            payload, gold = case((expected["tokens"], 1, 8, 1), 0, tok)
            if fingerprint(payload) != expected["digest"]:
                raise ValueError("Phase 7 anchor drift")
            receipt = ref(payload["state"], payload["questions"], False)
            answer = receipt["result"]["answers"]["ticket1"]
            validate(answer["choice"], answer["probabilities"], list(expected["probabilities"]))
            rows.append(dict(**expected, actual=answer, gold=gold[0], ms=receipt["ms"]))
        save(out / "anchors.json", rows)
        return
    for size in (1024, 16384):
        for n in (4, 16):
            for lane in range(4):
                payload, gold = case((size, n, 8, 4), lane, tok)
                if mode == "on":
                    reset_prefix()
                rows = []
                start = time.perf_counter()
                for ident, part, label in projections(f"{size}-{n}-{lane}", payload, gold):
                    offered = time.perf_counter()
                    answer, usage = qwen(part, codes, mode)
                    rows.append(
                        dict(
                            id=ident,
                            digest=fingerprint(part),
                            gold=label[0],
                            answer=answer,
                            latency_ms=(time.perf_counter() - offered) * 1000,
                            **usage,
                        )
                    )
                save(
                    out / f"control-{size}-{n}-{lane}.json",
                    dict(
                        digest=fingerprint(payload), rows=rows, seconds=time.perf_counter() - start
                    ),
                )


def treatments(engine, phase9a=False):
    if engine == "decider":
        return [(policy, "fresh") for policy in POLICIES] + [
            ("full", "registered"),
            ("immutable", "registered"),
        ]
    policies = ("full", "structured", "summary") if phase9a else ("full",)
    return [(p, engine) for p in policies]


def main():
    from tokenizers import Tokenizer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("decider", "on", "off"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--phase9a", choices=("qwen3", "qwen35"))
    args = parser.parse_args()
    if args.phase9a and args.engine == "decider":
        parser.error("--phase9a selects a generative model")
    out = args.output / ("context-" + args.engine)
    out.mkdir()
    tok = Tokenizer.from_file("/models/decision/tokenizer.json")
    codes = []
    metadata = dict(fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest())
    import importlib.metadata

    if args.engine == "decider":
        model = Path("/models/decision")
        metadata.update(
            {
                k: importlib.metadata.version(k)
                for k in ("strands-decider", "torch", "transformers", "tokenizers")
            }
        )
        metadata["model_files"] = {
            n: hashlib.sha256((model / n).read_bytes()).hexdigest()
            for n in ("tokenizer.json", "readout.safetensors", "decision_config.json")
        }
        metadata["config"] = json.loads((model / "decision_config.json").read_text())
        warm()
    else:
        model = Path("/models/hybrid" if args.phase9a == "qwen35" else "/models/generation")
        if args.phase9a:
            metadata.update(
                model=args.phase9a,
                revision=os.environ["MODEL_REVISION"],
                cache=args.engine,
                config_sha256=hashlib.sha256((model / "config.json").read_bytes()).hexdigest(),
                versions={
                    k: importlib.metadata.version(k)
                    for k in ("vllm", "torch", "transformers", "tokenizers")
                },
            )
        qt = Tokenizer.from_file(str(model / "tokenizer.json"))
        pieces = [qt.encode(c, add_special_tokens=False).ids for c in CODES]
        if any(len(p) != 1 for p in pieces) or len({p[0] for p in pieces}) != len(CODES):
            raise ValueError("Qwen action codes are not unique single tokens")
        codes = [p[0] for p in pieces]
        metadata["tokenizer_sha256"] = hashlib.sha256(
            (model / "tokenizer.json").read_bytes()
        ).hexdigest()
        metadata["codes"] = codes
    save(out / "metadata.json", metadata)
    historical(out, args.engine, tok, codes)
    sessions = [list(group) for _, group in groupby(agent_cases(), key=lambda s: s["trace"])]
    for split in ("dev", "heldout"):
        selected = [s for s in sessions if s[0]["split"] == split]
        for repeat in range(1 if split == "dev" else SETTINGS["repeats"]):
            random.Random(SETTINGS["seed"] + repeat).shuffle(selected)
            for steps in selected:
                arms = treatments(args.engine, bool(args.phase9a))
                random.Random(f"{steps[0]['trace']}/{repeat}").shuffle(arms)
                for policy, mode in arms:
                    record = one_trace(steps, policy, mode, tok, codes)
                    save(
                        out / f"{split}-{repeat}-{record['trace']}-{policy}-{mode}.json",
                        dict(split=split, repeat=repeat, **record),
                    )
                    if split == "dev" and any("error" in r for r in record["rows"]):
                        raise RuntimeError(f"Development smoke failed: {record['rows']}")
            print(split, repeat, "complete", flush=True)


if __name__ == "__main__":
    main()
