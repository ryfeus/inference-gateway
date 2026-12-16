"""Loaded only into the disposable trial's block_pool module, on its scheduler thread."""

import hashlib
import json
from pathlib import Path


class Observation:
    def __init__(self, target):
        self.target = target
        self.held = []
        self.hashes = []
        self.evicted = 0

    def reserve(self, pool, request, blocks, count, size):
        n = self.target["length"]
        if self.held or not self.target["protect"] or count * size < n:
            return
        if n % size or size != 64:
            raise ValueError("Unaligned hold")
        ids = list(request.prompt_token_ids[:n])
        if hashlib.sha256(json.dumps(ids).encode()).hexdigest() != self.target["sha"]:
            return
        selected = blocks[: n // size]
        if len({b.block_id for b in selected}) != n // size or any(
            b.is_null or b.block_hash is None or b.ref_cnt < 1 for b in selected
        ):
            raise ValueError("Incomplete block coverage")
        pool.touch(selected)
        self.held = list(selected)
        self.hashes = [b.block_hash for b in selected]

    def release(self, pool):
        if any(
            b.ref_cnt != 1 or b.block_hash != h for b, h in zip(self.held, self.hashes, strict=True)
        ):
            raise ValueError("Reservation lost or still active")
        before = pool.get_num_free_blocks()
        held = len(self.held)
        if held:
            pool.free_blocks(reversed(self.held))
        self.held = []
        self.hashes = []
        after = pool.get_num_free_blocks()
        if after - before != held or after != pool.num_gpu_blocks - 1:
            raise ValueError("Leaked block reference")
        return dict(
            target=self.target,
            blocks=pool.num_gpu_blocks,
            evicted=self.evicted,
            held=held,
            free_before=before,
            free_after=after,
        )


def install(cls, directory=Path("/out")):
    cache = cls.cache_full_blocks
    evict = cls._maybe_evict_cached_block
    reset = cls.reset_prefix_cache

    def observe(
        self, request, blocks, num_cached_blocks, num_full_blocks, block_size, *args, **kwargs
    ):
        result = cache(
            self, request, blocks, num_cached_blocks, num_full_blocks, block_size, *args, **kwargs
        )
        if self._trial is not None:
            self._trial.reserve(self, request, blocks, num_full_blocks, block_size)
        return result

    def retire(self, block):
        removed = evict(self, block)
        if removed and self._trial is not None:
            self._trial.evicted += 1
        return removed

    def boundary(self):
        record = self._trial.release(self) if self._trial else None
        ok = reset(self)
        if not ok:
            raise ValueError("Reset refused")
        if record:
            with (directory / "pool.jsonl").open("a") as f:
                print(json.dumps(record), file=f)
        target = json.loads((directory / "target.json").read_text())
        self._trial = Observation(target) if target else None
        return ok

    cls._trial = None
    cls.cache_full_blocks = observe
    cls._maybe_evict_cached_block = retire
    cls.reset_prefix_cache = boundary
