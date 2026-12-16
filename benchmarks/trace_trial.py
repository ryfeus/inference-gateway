"""Replay dependent agent decisions against a loopback engine on one GPU."""

import argparse
import hashlib
import json
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from decision_trial import validate
from trace_cases import ARMS, FIXTURE, TRACES, snapshot


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Registrations:
    """Concurrent identical states wait on the same in-progress registration."""

    def __init__(self):
        self.entries = {}
        self.lock = threading.Lock()

    def acquire(self, state, create):
        with self.lock:
            future = self.entries.get(state)
            created = future is None
            if created:
                self.entries[state] = future = Future()
            waiting = not created and not future.done()
        if created:
            try:
                future.set_result(create(state))
            except Exception as exc:
                future.set_exception(exc)
                with self.lock:
                    del self.entries[state]
        return future.result(), created, waiting


class Backend:
    def __init__(self, engine):
        self.engine = engine
        self.lock = threading.Lock()
        self.registrations = Registrations()
        if engine.startswith("qwen"):
            from decision_cases import CODES
            from tokenizers import Tokenizer

            tokenizer = Tokenizer.from_file("/models/hybrid/tokenizer.json")
            tokens = [tokenizer.encode(c, add_special_tokens=False).ids for c in CODES]
            if any(len(t) != 1 for t in tokens) or len({t[0] for t in tokens}) != len(tokens):
                raise ValueError("Candidate codes must be unique single tokens")
            self.codes = [t[0] for t in tokens]
        if engine == "clm":
            import torch
            from clm import Embedder, Engine

            torch.set_num_threads(1)
            embedder = Embedder(
                url="http://127.0.0.1:8000/v1/embeddings", max_tokens=None, cache_size=0
            )
            self.model = Engine(
                embedder=embedder,
                checkpoint="/models/clm-heads/CLM_v0.1-8B.pt",
                device="cpu",
                action_cache="0",
            )

    def reset(self, mode):
        if self.engine == "clm":
            from candidate_trial import start_session

            start_session(self.model, mode)
        if self.engine == "qwen35-on":
            from context_trial import reset_prefix

            reset_prefix()

    def release(self):
        from state_trial import delete, handle

        for future in self.registrations.entries.values():
            delete(handle(future.result()))
        self.registrations = Registrations()

    def stats(self, mode):
        if mode == "registered":
            from state_trial import health

            return health()["cache"]
        return {}

    def infer(self, state, questions, mode):
        from state_trial import handle, query, ref, register

        payload = dict(state=state, questions=questions)
        if self.engine.startswith("qwen"):
            from context_trial import qwen

            a, usage = qwen(payload, self.codes, self.engine.split("-")[1])
            a["probabilities"] = dict(zip(a["keys"], a["probabilities"], strict=True))
            return {"action": a}, usage
        if self.engine == "clm":
            from candidate_trial import decide

            start = time.perf_counter()
            with self.lock:
                queue = (time.perf_counter() - start) * 1000
                usage = decide(self.model, payload)
            return {"action": usage.pop("answer")}, dict(client_queue_ms=queue, **usage)
        usage = {}
        if mode == "registered":
            r, created, waiting = self.registrations.acquire(state, register)
            usage.update(
                new_registration=created,
                coalesced=waiting,
                registration_ms=r["ms"] if created else 0,
            )
            response = query(handle(r), questions)
        else:
            response = ref(state, questions, mode == "joint")
        usage["timing"] = response["result"].get("timing", {})
        return response["result"]["answers"], usage


def replay(trace, mode, backend, start, root):
    def offset():
        return (time.perf_counter() - start) * 1000

    rows = []
    parent_end = root
    for idx, stage in enumerate(trace["stages"]):
        eligible = max(root + stage["release_ms"], parent_end)
        time.sleep(max(0, eligible - offset()) / 1000)
        views = snapshot(trace, idx, "latest" if mode == "latest" else "full")
        offers = stage["questions"]
        groups = [offers] if mode == "joint" else [[q] for q in offers]
        for group in groups:
            active = {}
            pending = []
            for q in group:
                family = q["family"]
                v = views[family]
                criteria = v["question"]["criteria"]
                row = dict(
                    trace=trace["id"],
                    stage=idx,
                    family=family,
                    root_ms=root,
                    eligible_ms=eligible,
                    state_sha=digest(v["state"]),
                    catalog_sha=digest(json.dumps(list(criteria.items()))),
                    state_version=1 if trace["layout"] == "immutable" else idx + 1,
                    catalog_revision=stage["catalog_revision"],
                    payload_sha=v["digest"],
                    visible=v["visible"],
                    dispatch_ms=None,
                    answer=None,
                    usage={},
                )
                withdraw = None if q["withdraw_ms"] is None else eligible + q["withdraw_ms"]
                pending.append((row, withdraw))
            dispatch = offset()
            for row, withdraw in pending:
                if withdraw is None or withdraw > dispatch:
                    row["dispatch_ms"] = dispatch
                    key = row["family"] if mode == "joint" else "action"
                    active[key] = views[row["family"]]["question"]
            answers, usage, error, status = {}, {}, None, "ok"
            if active:
                try:
                    answers, usage = backend.infer(views[group[0]["family"]]["state"], active, mode)
                    if set(answers) != set(active):
                        raise ValueError("Incomplete response")
                    for k, a in answers.items():
                        validate(a["choice"], a["probabilities"], list(active[k]["criteria"]))
                except (RuntimeError, ValueError, KeyError, OSError, TypeError) as exc:
                    error = str(exc)
                    status = (
                        "rejected"
                        if getattr(exc, "code", 0) in (429, 503, 504)
                        or any(f"returned {n}," in error for n in (429, 503, 504))
                        else "error"
                    )
            drained = offset()
            for row, withdraw in pending:
                submitted = row["dispatch_ms"] is not None
                cancelled = withdraw is not None and withdraw <= drained
                if submitted:
                    row.update(
                        answer=answers.get(row["family"] if mode == "joint" else "action"),
                        usage=usage,
                        error=error,
                    )
                row.update(
                    status="cancelled" if cancelled else status,
                    done_ms=withdraw if cancelled else drained,
                    drain_ms=drained,
                )
                rows.append(row)
        parent_end = offset()
        for row in rows[-len(offers) :]:
            row["stage_end_ms"] = parent_end
    return rows


def cohort(traces, profile, mode, backend):
    start = time.perf_counter()
    if profile == "burst":
        with ThreadPoolExecutor(max_workers=len(traces)) as pool:
            futures = [pool.submit(replay, t, mode, backend, start, t["root_ms"]) for t in traces]
            groups = [f.result() for f in futures]
    else:
        groups = [
            replay(t, mode, backend, start, (time.perf_counter() - start) * 1000) for t in traces
        ]
    return dict(
        seconds=time.perf_counter() - start,
        rows=[r for g in groups for r in g],
        cache=backend.stats(mode),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=ARMS)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    start = time.perf_counter()
    backend = Backend(args.engine)
    (args.out / "trace-metadata.json").write_text(
        json.dumps(
            dict(
                engine=args.engine,
                fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
                client_init_ms=(time.perf_counter() - start) * 1000,
            )
        )
    )
    with (args.out / "trace.jsonl").open("w", buffering=1) as out:
        for split in ("dev", "heldout"):
            for repeat in range(1 if split == "dev" else 2):
                for workload in ("handoff", "verification"):
                    traces = [
                        t for t in TRACES if t["split"] == split and t["workload"] == workload
                    ]
                    for profile in ["serial"] if split == "dev" else ["serial", "burst"]:
                        for mode in (
                            ARMS[args.engine] if repeat == 0 else reversed(ARMS[args.engine])
                        ):
                            backend.reset(mode)
                            try:
                                for temp in ("cold", "warm"):
                                    cell = cohort(traces, profile, mode, backend)
                                    cell.update(
                                        engine=args.engine,
                                        mode=mode,
                                        workload=workload,
                                        profile=profile,
                                        repeat=repeat,
                                        temperature=temp,
                                        split=split,
                                    )
                                    out.write(json.dumps(cell) + "\n")
                                    if split == "dev" and any(
                                        r["status"] not in ("ok", "cancelled") for r in cell["rows"]
                                    ):
                                        raise ValueError(
                                            "Development smoke failed, see trace.jsonl"
                                        )
                            finally:
                                backend.release()


if __name__ == "__main__":
    main()
