"""Run the pinned scheduler with an in-memory trace of admissions and batch boundaries."""

import argparse
import asyncio
import hashlib
import json
import os
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path

import torch
from backend import Backend
from dispatch_cases import WORKLOADS, offers
from dispatch_trial import calibration, clock, memory, ramp, raw_case, worker
from scheduler import Scheduler
from tail_cases import key, registration_offset, schedule, trials
from tokenizers import Tokenizer
from trace_cases import FIXTURE

# Child tasks created for withdrawals inherit the same logical offer.
current = ContextVar("current", default=None)


class Observed(Scheduler):
    def enqueue(self, *args, **kwargs):
        future = super().enqueue(*args, **kwargs)
        record = current.get()
        if record is not None:
            event, epoch, trace = record
            job = self.pending[-1]
            job.offer = key(event)
            job.epoch = epoch
            job.trace = trace
            trace["admitted"].append([job.offer, 1000 * (job.created - epoch)])
        return future

    async def dispatch(self, group):
        head = group[0]
        if not hasattr(head, "offer"):
            return await super().dispatch(group)
        start = clock()
        await super().dispatch(group)
        head.trace["batches"].append(
            dict(
                dispatch=self.sequence,
                items=[j.offer for j in group],
                start=1000 * (start - head.epoch),
                end=1000 * (clock() - head.epoch),
            )
        )


async def probes(backend, tok, emit):
    async with worker(backend, window=0.004) as s:
        for rep in range(3):
            for size in (1024, 2048, 4096):
                p = raw_case(tok, size, 150 + rep, 1, 4)
                store = await s.register(p["state"], "gpu")
                if store["status"] != "encoded":
                    raise ValueError("Unexpected registration reuse")
                emit(
                    "probe",
                    repeat=rep,
                    size=size,
                    tokens=store["state_tokens"],
                    service_ms=store["timing"]["service_ms"],
                )
                if size < 4096:
                    for width in (1, 2, 3, 4):
                        group = await asyncio.gather(
                            *(
                                s.decisions(store["state_id"], p["questions"], 1, None, "bucket")
                                for _ in range(width)
                            )
                        )
                        t = group[0]["timing"]
                        if t["batch_requests"] != width:
                            raise ValueError("Incomplete calibration batch")
                        emit(
                            "question",
                            repeat=rep,
                            size=size,
                            width=width,
                            service_ms=t["service_ms"],
                        )
                s.registry.retire(s.registry.get(store["state_id"]), "deletions")


async def main(out):
    tok = Tokenizer.from_file("/models/decision/tokenizer.json")
    backend = Backend("/models/decision", os.environ["DEC_REV"], "loopback-lab")
    with (out / "tail.jsonl").open("w", buffering=1) as f:

        def emit(experiment, **data):
            f.write(json.dumps(dict(experiment=experiment, **data)) + "\n")
            if experiment in ("ramp", "drained", "costs", "prepared"):
                print(
                    experiment,
                    data.get("workload", ""),
                    data.get("condition", ""),
                    data.get("repeat", ""),
                    flush=True,
                )

        costs = await calibration(backend, tok, emit)
        emit("costs", **asdict(costs))
        await probes(backend, tok, emit)
        cold = {
            e["name"]: raw_case(tok, e["length"], i + 80)["state"]
            for i, e in enumerate(offers("handoff"))
            if e["kind"] == "cold"
        }
        async with worker(backend) as s:
            for w in WORKLOADS:
                for e in offers(w):
                    if e["kind"] == "cold" or e["phase"] != "low":
                        continue
                    payload = dict(state=e["state"], questions={"action": e["question"]})
                    ref = await s.enqueue("reference", (payload, False))
                    emit(
                        "reference",
                        workload=w,
                        name=e["name"],
                        digest=e["digest"],
                        tokens=len(backend.state_ids(e["state"])),
                        answer=ref["answers"]["action"],
                    )
        emit(
            "prepared",
            namespace=backend.namespace,
            revision=os.environ["DEC_REV"],
            fixture=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
            cold_tokens={k: len(backend.state_ids(text)) for k, text in cold.items()},
        )
        for w, condition, rep in trials():
            trace = dict(admitted=[], batches=[])

            def observe(event, epoch, trace=trace):
                current.set((event, epoch, trace))

            def collect(experiment, condition=condition, trace=trace, **data):
                emit(experiment, condition=condition, **trace, **data)

            await ramp(
                backend,
                w,
                schedule(w, condition),
                cold,
                "fifo",
                costs,
                rep,
                collect,
                scheduler=Observed,
                observe=observe,
            )
        emit("drained", memory=memory(backend), gpu=torch.cuda.get_device_name())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--offset", type=int, default=15)
    args = parser.parse_args()
    with registration_offset(args.offset):
        asyncio.run(main(args.out))
