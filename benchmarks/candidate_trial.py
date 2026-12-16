"""Phase 9B native CLM decision replay with isolated action-vector reuse."""

import argparse
import importlib.metadata
import json
import random
import time
from itertools import groupby
from pathlib import Path

from decision_cases import DOMAINS, OPERATIONS, agent_cases, fingerprint
from decision_context import build

FIXTURE = Path("experiments/agent-decisions-v1.json")
POLICIES = ("full", "structured", "summary")
MODES = ("fresh", "cached")
STAGES = ("cold", "repeat", "reorder", "edit", "novel")


def ms(start):
    return (time.perf_counter() - start) * 1000


class ActionProbe:
    """Route only action projections through the engine's native arena."""

    def __init__(self, arena):
        self.arena = arena
        self.metrics = {}

    def get(self, namespace, dim, texts, compute):
        start = time.perf_counter()
        if namespace.endswith("/state"):
            result = compute(texts)
            self.metrics["state_ms"] = ms(start)
            return result
        if not namespace.endswith("/action"):
            raise ValueError(f"Unexpected projection namespace {namespace}")

        encoded = 0
        encode_ms = 0.0

        def measured(missing):
            nonlocal encoded, encode_ms
            started = time.perf_counter()
            vectors = compute(missing)
            encoded += len(missing)
            encode_ms += ms(started)
            return vectors

        if self.arena is None:
            result = measured(texts)
            used = 0
        else:
            result = self.arena.get(namespace, dim, texts, measured)
            used = len(self.arena.pools[dim].slots)
        elapsed = ms(start)
        self.metrics.update(
            action_encodes=encoded,
            action_hits=len(texts) - encoded,
            action_encode_ms=encode_ms,
            action_lookup_ms=elapsed - encode_ms,
            vector_bytes=used * dim * result.element_size(),
        )
        return result


def start_session(engine, mode):
    from clm.cache import VectorArena

    arena = None
    if mode == "cached":
        arena = VectorArena("cpu", "1MiB")
        arena.reserve(engine.heads["clm-latest"].proj_dim, 1.0)
    engine.arena = ActionProbe(arena)


def decide(engine, payload):
    start = time.perf_counter()
    result = engine.answer(**payload)
    elapsed = ms(start)
    stages = dict(engine.arena.metrics)
    return dict(
        answer=result["answers"]["action"],
        input_tokens=result["usage"]["input_tokens"],
        other_ms=elapsed
        - sum(stages[k] for k in ("state_ms", "action_lookup_ms", "action_encode_ms")),
        **stages,
    )


def agent_session(engine, steps, policy, mode, settings):
    start_session(engine, mode)
    rows = []
    start = time.perf_counter()
    for step in steps:
        offered = time.perf_counter()
        payload, _ = build(step, policy, None, settings)
        row = decide(engine, payload)
        row["latency_ms"] = ms(offered)
        rows.append(row)
    seconds = time.perf_counter() - start
    for step, row in zip(steps, rows, strict=True):
        payload, _ = build(step, policy, None, settings)
        row.update(
            id=step["id"], gold=step["gold"], slo_ms=step["slo_ms"], digest=fingerprint(payload)
        )
    return dict(policy=policy, mode=mode, trace=steps[0]["trace"], seconds=seconds, rows=rows)


def catalog_sequence(count, noise, repeat):
    catalog = [
        (f"{domain}_{op}", f"{description} for the {domain}")
        for domain in DOMAINS
        for op, description in OPERATIONS
    ]
    random.Random(9000 + count + repeat).shuffle(catalog)
    actions = dict(catalog[:count])
    target = list(actions)[count // 2]
    state = "Archive records:" + " idle" * noise + "\nRequest: " + actions[target] + "."
    reversed_actions = dict(reversed(list(actions.items())))
    edited = dict(reversed_actions)
    edited[target] += " using the approved procedure"
    novel = {key: text + " for today's work item" for key, text in actions.items()}
    for stage, criteria in zip(
        STAGES, (actions, actions, reversed_actions, edited, novel), strict=True
    ):
        q = dict(
            type="choice",
            instructions="Choose the action requested in the work item.",
            criteria=criteria,
        )
        yield stage, dict(state=state, questions={"action": q}), target


def main():
    import torch
    from clm import Embedder, Engine

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("checkpoint")
    args = parser.parse_args()
    torch.set_num_threads(1)
    settings = json.loads(FIXTURE.read_bytes())
    embedder = Embedder(url="http://127.0.0.1:8000/v1/embeddings", max_tokens=None, cache_size=0)
    engine = Engine(embedder=embedder, checkpoint=args.checkpoint, device="cpu", action_cache="0")
    head = engine.heads["clm-latest"]
    metadata = dict(
        head_dim=head.proj_dim,
        logit_scale_exp=head.scale,
        reserved_bytes=1024**2,
        cpu_threads=1,
        versions={
            k: importlib.metadata.version(k) for k in ("torch", "vllm", "numpy", "transformers")
        },
    )
    (args.out / "metadata.json").write_text(json.dumps(metadata) + "\n")
    sessions = [list(steps) for _, steps in groupby(agent_cases(), key=lambda s: s["trace"])]
    with (args.out / "agents.jsonl").open("w") as out:
        for split in ("dev", "heldout"):
            for repeat in range(1 if split == "dev" else settings["repeats"]):
                ordered = [s for s in sessions if s[0]["split"] == split]
                rng = random.Random(settings["seed"] + repeat)
                rng.shuffle(ordered)
                for steps in ordered:
                    arms = [(p, m) for p in POLICIES for m in MODES]
                    rng.shuffle(arms)
                    for policy, mode in arms:
                        session = agent_session(engine, steps, policy, mode, settings)
                        out.write(json.dumps(dict(split=split, repeat=repeat, **session)) + "\n")
                        out.flush()
                print("Completed agent replay", split, repeat, flush=True)
    with (args.out / "catalogs.jsonl").open("w") as out:
        for repeat in range(3):
            for noise in (0, 2048):
                for count in (2, 8, 32, 64):
                    batches = (1, 32) if (noise, count) == (0, 64) else (32,)
                    for batch in batches:
                        embedder.batch = batch
                        for mode in MODES[:: 1 if repeat % 2 == 0 else -1]:
                            start_session(engine, mode)
                            for stage, payload, gold in catalog_sequence(count, noise, repeat):
                                start = time.perf_counter()
                                row = decide(engine, payload)
                                row.update(
                                    latency_ms=ms(start),
                                    mode=mode,
                                    stage=stage,
                                    count=count,
                                    noise=noise,
                                    repeat=repeat,
                                    batch=batch,
                                    gold=gold,
                                    digest=fingerprint(payload),
                                )
                                out.write(json.dumps(row) + "\n")
                            out.flush()
            print("Completed catalog replay", repeat, flush=True)


if __name__ == "__main__":
    main()
