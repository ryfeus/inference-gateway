"""Mounted only on disposable Phase 23 servers. Log local clocks and no raw inputs."""

import hashlib
import json
import time


def install(cls, directory):
    add, schedule, reset = cls.add_request, cls.schedule, cls.reset_prefix_cache
    waiting = {}
    journal = directory / "queue.jsonl"

    def record(row):
        with journal.open("a") as stream:
            print(json.dumps(row, allow_nan=False), file=stream)

    def enqueue(self, request, *args, **kwargs):
        key = request.request_id
        if key in waiting:
            raise ValueError("Duplicate admission")
        result = add(self, request, *args, **kwargs)
        waiting[key] = (time.monotonic_ns(), request)
        return result

    def step(self, *args, **kwargs):
        result = schedule(self, *args, **kwargs)
        stamp = time.monotonic_ns()
        assigned = result.num_scheduled_tokens
        if assigned:
            first = []
            for key in assigned:
                if key in waiting:
                    since, request = waiting.pop(key)
                    prompt = json.dumps(list(request.prompt_token_ids)).encode()
                    first.append([hashlib.sha256(prompt).hexdigest(), since])
            record(dict(ns=stamp, first=first, width=len(assigned), tokens=sum(assigned.values())))
        return result

    def boundary(self, *args, **kwargs):
        ok = reset(self, *args, **kwargs)
        if waiting or not ok:
            raise ValueError("Undrained scheduler")
        record(dict(reset=True))
        return ok

    cls.add_request, cls.schedule, cls.reset_prefix_cache = enqueue, step, boundary
