"""Synchronized, isolated probes of the pinned native backend; outside the HTTP measurements."""

import argparse
import importlib.metadata
import time
from pathlib import Path

from decision_cases import CONFIG, case, control
from decision_trial import save


def main():
    import torch
    from strands_decider import decision
    from strands_decider.core import Request

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    engine = decision.load_decision_engine("/models/decision", device="cuda")
    engine.evaluate(Request.model_validate(control(2)[0]))
    events = []
    originals = (engine.backend._decode, decision.render, decision.read)
    original_decode, render, read = originals

    def decode(ids, mask, positions, cache=None, pixels=None):
        torch.cuda.synchronize()
        start = time.perf_counter()
        hidden = original_decode(ids, mask, positions, cache, pixels)
        torch.cuda.synchronize()
        ev = dict(
            stage="fused" if cache is None else "questions" if cache.frozen else "state",
            rows=ids.shape[0],
            width=ids.shape[1],
            ms=(time.perf_counter() - start) * 1000,
        )
        if ev["stage"] == "state":
            stores = {
                t.untyped_storage().data_ptr(): t.untyped_storage().nbytes()
                for pair in cache.layers.values()
                for t in pair
            }
            ev.update(state_bytes=sum(stores.values()), writing_layers=len(cache.layers))
        events.append(ev)
        return hidden

    def render_timed(*a, **kw):
        start = time.perf_counter()
        result = render(*a, **kw)
        events.append(dict(stage="render", ms=(time.perf_counter() - start) * 1000))
        return result

    def read_timed(rows, *a, **kw):
        start = time.perf_counter()
        result = read(rows, *a, **kw)
        events.append(
            dict(stage="readout", bytes=rows.nbytes, ms=(time.perf_counter() - start) * 1000)
        )
        return result

    engine.backend._decode, decision.render, decision.read = decode, render_timed, read_timed
    records = []
    for size in CONFIG["state_tokens"]:
        for nq in CONFIG["questions"]:
            payload, _ = case((size, nq, 8, 1), 0, engine.tokenizer)
            request = Request.model_validate(payload)
            for reuse in [True] if nq == 1 else [True, False]:
                events.clear()
                torch.cuda.empty_cache()
                torch.cuda.reset_peak_memory_stats()
                engine.backend.reuse_state = reuse
                row = dict(
                    size=size, questions=nq, reuse=reuse, base_bytes=torch.cuda.memory_allocated()
                )
                start = time.perf_counter()
                try:
                    response = engine.evaluate(request)
                    row["answers"] = response.model_dump()["answers"]
                except torch.OutOfMemoryError:
                    row["error"] = "CUDA out of memory"
                row.update(
                    ms=(time.perf_counter() - start) * 1000,
                    events=list(events),
                    peak_bytes=torch.cuda.max_memory_allocated(),
                    reserved_bytes=torch.cuda.max_memory_reserved(),
                )
                records.append(row)
                save(
                    args.out / "profile.json",
                    {
                        "versions": {
                            k: importlib.metadata.version(k)
                            for k in ("torch", "transformers", "strands-decider")
                        },
                        "records": records,
                    },
                )
                print(size, nq, reuse, round(row["ms"]), flush=True)


if __name__ == "__main__":
    main()
