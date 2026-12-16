"""Frozen-state adapter for the pinned Strands Decider 0.4.0 Transformers implementation."""

import hashlib
import importlib.metadata
import json
import time
from pathlib import Path

import torch
from registry import Fault
from strands_decider.backends.transformers_attention import StateCache
from strands_decider.core import Request, read, render
from strands_decider.core.prompt import encode, render_content, state_part
from strands_decider.decision import load_decision_engine


def storage_bytes(cache):
    stores = {
        t.untyped_storage().data_ptr(): t.untyped_storage().nbytes()
        for pair in cache.layers.values()
        for t in pair
    }
    return sum(stores.values())


def copy_cache(cache, device):
    out = StateCache()
    out.layers = {i: tuple(t.to(device, copy=True) for t in kv) for i, kv in cache.layers.items()}
    out.freeze(cache.length)
    return out


def row_cache(caches):
    first = caches[0]
    if all(c is first for c in caches):
        return first
    if any(c.length != first.length for c in caches):
        raise ValueError("Mixed-state rows require the same position offset")
    out = StateCache()
    out.layers = {
        i: tuple(torch.cat([c.layers[i][j] for c in caches], dim=0) for j in (0, 1))
        for i in first.layers
    }
    out.freeze(first.length)
    return out


def synced_ms(start):
    torch.cuda.synchronize()
    return (time.perf_counter() - start) * 1000


class Backend:
    def __init__(self, path, revision, scope):
        if Path(path, ".phase8-revision").read_text().strip() != revision:
            raise ValueError("The installed checkpoint does not match the requested revision")
        self.engine = load_decision_engine(path, device="cuda")
        self.native = self.engine.backend
        version = importlib.metadata.version("strands-decider")
        if version != "0.4.0":
            raise ValueError("Unvalidated Decider cache adapter version")
        identity = dict(
            adapter="frozen-state-v1",
            scope=scope,
            model=revision,
            decider=version,
            transformers=importlib.metadata.version("transformers"),
            torch=torch.__version__,
            dtype=str(self.native.model.dtype),
            attention="prefix_bidir",
            files={
                n: hashlib.sha256(Path(path, n).read_bytes()).hexdigest()
                for n in ("tokenizer.json", "decision_config.json", "readout.safetensors")
            },
        )
        self.namespace = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        ids = self.state_ids("warm up")
        with torch.inference_mode():
            cache = self.freeze(ids)
            size = storage_bytes(cache)
            self.per_token, rem = divmod(size, len(ids))
            if rem:
                raise ValueError("Cannot bound frozen-state storage from the calibration pass")

    def memory(self):
        device = self.native.device
        return dict(
            allocated=torch.cuda.memory_allocated(device),
            reserved=torch.cuda.memory_reserved(device),
        )

    def state_bytes(self, length):
        return length * self.per_token

    def state_ids(self, text):
        ids = encode(self.engine.tokenizer, state_part(render_content(text), ()))
        if len(ids) >= self.engine.max_length:
            raise Fault(422, "State exceeds native context length")
        return ids

    def questions(self, questions, length):
        req = Request.model_validate({"state": "", "questions": questions})
        rendered = render(req, self.engine.tokenizer)
        if any(
            length + len(q.question_ids) > self.engine.max_length
            for q in rendered.questions.values()
        ):
            raise Fault(422, "State and question exceed native context length")
        return rendered

    def freeze(self, ids):
        native = self.native
        cache = StateCache()
        native._decode(
            torch.tensor([ids], device=native.device),
            None,
            torch.arange(len(ids), device=native.device).view(1, -1),
            cache,
            {},
        )
        cache.freeze(len(ids))
        return cache

    @torch.inference_mode()
    def encode(self, ids, tier):
        start = time.perf_counter()
        cache = self.freeze(ids)
        encode_ms = synced_ms(start)
        size = storage_bytes(cache)
        if size != self.state_bytes(len(ids)):
            raise RuntimeError("Unexpected native frozen-cache allocation")
        offload_ms = 0.0
        if tier == "cpu":
            start = time.perf_counter()
            cache = copy_cache(cache, "cpu")
            offload_ms = synced_ms(start)
        return cache, dict(encode_ms=encode_ms, offload_ms=offload_ms, bytes=size)

    def reference(self, payload, reuse):
        request = Request.model_validate(payload)
        previous = self.native.reuse_state
        try:
            self.native.reuse_state = reuse
            return {"answers": self.engine.evaluate(request).model_dump()["answers"]}
        finally:
            self.native.reuse_state = previous

    @torch.inference_mode()
    def evaluate(self, jobs):
        start = time.perf_counter()
        caches = {}
        transferred = 0
        for job in jobs:
            e = job.entry
            if e not in caches:
                caches[e] = e.cache
                if e.tier == "cpu":
                    caches[e] = copy_cache(e.cache, self.native.device)
                    transferred += e.size
        restore_ms = synced_ms(start) if transferred else 0.0
        ordered = [
            (q.question_ids, caches[job.entry])
            for job in jobs
            for q in job.value.questions.values()
        ]
        rows = []
        batches = []
        start = time.perf_counter()
        for batch in self.native._batches(jobs[0].entry.length, [ids for ids, _ in ordered]):
            offset = len(rows)
            cache = row_cache([c for _, c in ordered[offset : offset + len(batch)]])
            rows.extend(self.native._question_pass(cache, batch))
            batches.append(len(batch))
        host = torch.stack(rows).float().cpu().numpy()
        question_ms = synced_ms(start)
        start = time.perf_counter()
        outputs = []
        offset = 0
        for job in jobs:
            r = job.value
            end = offset + len(r.questions)
            answers = read(host[offset:end], self.engine.config, r, weight=self.engine.weight)
            outputs.append(dict(answers=answers))
            offset = end
        return outputs, dict(
            restore_ms=restore_ms,
            transfer_bytes=transferred,
            question_ms=question_ms,
            readout_ms=(time.perf_counter() - start) * 1000,
            batch_rows=batches,
            distinct_states=len(caches),
        )
