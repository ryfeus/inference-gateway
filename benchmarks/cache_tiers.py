"""Isolated BF16 prefix storage microbenchmark with a process-restart readback."""

import argparse
import hashlib
import json
import mmap
import os
import time
from pathlib import Path

from pressure_cases import CFG, digest, labeled


def identity(prefix, shape):
    return dict(
        schema=1,
        model=CFG["model"],
        revision=CFG["revision"],
        dtype="bf16",
        scope="single-lab-run",
        prompt=digest(prefix),
        shape=list(shape),
    )


def check_manifest(meta, expected, size, checksum):
    if meta != {**expected, "bytes": size, "checksum": checksum}:
        raise ValueError("Invalid KV identity, byte length or checksum")


def publish(directory, meta, view):
    path = directory / "prefix.kv"
    tmp = directory / "prefix.tmp"
    with tmp.open("wb") as f:
        f.write(view)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
    record = dict(meta, bytes=len(view), checksum=hashlib.sha256(view).hexdigest())
    manifest = directory / "manifest.json"
    tmp.write_text(json.dumps(record))
    tmp.replace(manifest)


def read_direct(directory, expected, view):
    """Require an aligned direct read. No fallback to a page-cache hit."""
    meta = json.loads((directory / "manifest.json").read_text())
    fd = os.open(directory / "prefix.kv", os.O_RDONLY | os.O_DIRECT)
    try:
        if os.fstat(fd).st_size != len(view):
            raise ValueError("Truncated KV file")
        start = time.perf_counter()
        n = os.preadv(fd, [view], 0)
        io_ms = (time.perf_counter() - start) * 1000
        if n != len(view):
            raise ValueError("Short direct read")
        check_manifest(meta, expected, n, hashlib.sha256(view).hexdigest())
        return io_ms
    finally:
        os.close(fd)


def main():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, DynamicCache

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["build", "restart"])
    cli.add_argument("--nvme", type=Path)
    args = cli.parse_args()
    model = (
        AutoModelForCausalLM.from_pretrained(
            "/models/generation",
            dtype=torch.bfloat16,
            attn_implementation="sdpa",
            local_files_only=True,
        )
        .to("cuda")
        .eval()
    )
    tokenizer = AutoTokenizer.from_pretrained("/models/generation", local_files_only=True)

    def clock():
        torch.cuda.synchronize()
        return time.perf_counter()

    def forward(ids, cache=None):
        return model(input_ids=ids, past_key_values=cache, use_cache=True, logits_to_keep=1)

    def cache_for(data):
        cache = DynamicCache()
        for i, layer in enumerate(data):
            cache.update(layer[0], layer[1], i)
        return cache

    def encode(text):
        return tokenizer.encode(text, add_special_tokens=False)

    def tensor(ids):
        return torch.tensor([ids], dtype=torch.long, device="cuda")

    def emit(**data):
        print(
            json.dumps(
                dict(
                    length=length,
                    repeat=repeat,
                    sha=digest(prefix + tail),
                    label=label,
                    action=args.action,
                    **data,
                )
            ),
            file=out,
            flush=True,
        )

    with torch.inference_mode(), Path(f"/out/tier-{args.action}.jsonl").open("x") as out:
        forward(tensor([100] * 128))
        for length in CFG["lengths"]:
            for repeat in range(CFG["tier_repeats"]):
                if args.action == "restart" and repeat != 0:
                    continue
                prefix, tail, label = labeled(encode, length, 3000 + repeat, repeat)
                full, suffix, head = tensor(prefix + tail), tensor(tail), tensor(prefix)
                cfg = model.config
                shape = (cfg.num_hidden_layers, 2, 1, cfg.num_key_value_heads, length, cfg.head_dim)
                size = (
                    2 * cfg.num_hidden_layers * 2 * cfg.num_key_value_heads * length * cfg.head_dim
                )
                meta = identity(prefix, shape)
                directory = args.nvme / f"{length}-{repeat}" if args.nvme else None
                if directory:
                    directory.mkdir(exist_ok=True)
                with mmap.mmap(-1, size) as buf, memoryview(buf) as view:
                    if args.action == "build":
                        start = clock()
                        cache = forward(head).past_key_values
                        built = clock()
                        frozen = torch.stack(
                            [torch.stack([layer.keys, layer.values]) for layer in cache.layers]
                        )
                        packed = clock()
                        if tuple(frozen.shape) != shape or frozen.dtype != torch.bfloat16:
                            raise ValueError("Unexpected cache layout")
                        cpu = torch.empty_like(frozen, device="cpu", pin_memory=True)
                        begin = clock()
                        cpu.copy_(frozen, non_blocking=True)
                        copied = clock()
                        if directory:
                            publish(
                                directory, meta, memoryview(cpu.view(torch.uint8).numpy()).cast("B")
                            )
                        saved = clock()
                        emit(
                            mode="build",
                            bytes=size,
                            encode_ms=(built - start) * 1000,
                            pack_ms=(packed - built) * 1000,
                            d2h_ms=(copied - begin) * 1000,
                            save_ms=(saved - copied) * 1000 if directory else None,
                        )
                        del cache
                        modes = ["full", "gpu", "ram"] + (["nvme"] if directory else [])
                        modes = modes[repeat:] + modes[:repeat]
                    else:
                        if not directory:
                            raise ValueError("A persisted snapshot is required")
                        cpu = torch.empty(shape, dtype=torch.bfloat16, pin_memory=True)
                        modes = ["restart"]
                    for mode in modes:
                        io = 0
                        start = clock()
                        if mode in ("restart", "nvme"):
                            io = read_direct(directory, meta, view)
                            cpu.copy_(torch.frombuffer(view, dtype=torch.bfloat16).view(shape))
                        ready = clock()
                        if mode in ("restart", "nvme", "ram"):
                            data = cpu.to("cuda", non_blocking=True)
                        elif mode == "gpu":
                            data = frozen
                        copied = clock()
                        result = (
                            forward(full) if mode == "full" else forward(suffix, cache_for(data))
                        )
                        token = int(result.logits[0, -1].argmax())
                        end = clock()
                        emit(
                            mode=mode,
                            token=token,
                            text=tokenizer.decode([token]),
                            io_ms=io,
                            stage_ms=(ready - start) * 1000,
                            h2d_ms=(copied - ready) * 1000,
                            forward_ms=(end - copied) * 1000,
                            total_ms=(end - start) * 1000,
                        )
                        del result
                if args.action == "build":
                    del data, frozen, cpu
            print(args.action, length, flush=True)


if __name__ == "__main__":
    main()
