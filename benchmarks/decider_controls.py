"""Replay the sixteen historical Qwen states on the Phase 8 Decider server."""

import argparse
import random
import time
from pathlib import Path

from decision_cases import CONFIG, case, fingerprint
from decision_trial import save
from state_trial import delete, group, handle, query, ref, register, warm


def cohort(out, tokenizer, size, count):
    states = []
    handles = []
    reg_start = time.perf_counter()
    try:
        for lane in range(4):
            payload, gold = case((size, count, 8, 4), lane, tokenizer)
            receipt = register(payload["state"])
            handles.append(handle(receipt))
            registration = {k: v for k, v in receipt["result"].items() if k != "state_id"}
            if registration["status"] != "encoded":
                raise ValueError("Historical state was already resident")
            registration["client_ms"] = receipt["ms"]
            states.append(dict(payload=payload, gold=gold, registration=registration))
        setup = time.perf_counter() - reg_start
        for lane, state in enumerate(states):
            p = state["payload"]
            questions = p["questions"]
            singles = [{k: q} for k, q in questions.items()]
            h = handles[lane]
            modes = ["single", "joint", "serial", "same"]
            random.Random(f"{CONFIG['seed']}-{size}-{count}-{lane}").shuffle(modes)
            measured = {}
            for mode in modes:
                if mode == "single":
                    tasks = [(ref, (p["state"], q, False)) for q in singles]
                elif mode == "joint":
                    tasks = [(ref, (p["state"], questions, True))]
                else:
                    batching = "same" if mode == "same" else "single"
                    tasks = [(query, (h, q, batching)) for q in singles]
                measured[mode] = group(tasks, parallel=mode == "same")
            save(
                out / f"control-{size}-{count}-{lane}.json",
                dict(
                    digest=fingerprint(p),
                    gold=dict(zip(questions, state["gold"], strict=True)),
                    candidates={k: list(q["criteria"]) for k, q in questions.items()},
                    registration=state["registration"],
                    modes=measured,
                ),
            )
        waves = []
        for key in states[0]["payload"]["questions"]:
            tasks = [
                (query, (h, {key: s["payload"]["questions"][key]}, "mixed"))
                for h, s in zip(handles, states, strict=True)
            ]
            waves.append(group(tasks, parallel=True))
        save(
            out / f"mixed-{size}-{count}.json",
            dict(
                registration_client_ms=sum(s["registration"]["client_ms"] for s in states),
                cohort_setup_s=setup,
                waves=waves,
                digests=[fingerprint(s["payload"]) for s in states],
            ),
        )
    finally:
        for h in handles:
            delete(h)


def main():
    from tokenizers import Tokenizer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output / "decider-controls"
    out.mkdir()
    tokenizer = Tokenizer.from_file("/models/decision/tokenizer.json")
    warm()
    for size in (1024, 16384):
        for count in (4, 16):
            cohort(out, tokenizer, size, count)
            print("Finished Decider ticket cohort", size, count, flush=True)


if __name__ == "__main__":
    main()
