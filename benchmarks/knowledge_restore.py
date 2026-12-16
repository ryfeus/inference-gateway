"""Single-stream, matched joint-forward and relocated document-KV experiments on the L4."""

import argparse
import json
import time
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from knowledge import CFG, DOCS, digest, namespace, questions, score, segments, select


def clock():
    torch.cuda.synchronize()
    return time.perf_counter()


def ids(values, device):
    return torch.tensor([values], device=device, dtype=torch.long)


def forward(model, tokens, cache=None):
    return model(
        input_ids=ids(tokens, model.device), past_key_values=cache, use_cache=True, logits_to_keep=1
    )


def tensor_bytes(value):
    if isinstance(value, dict):
        return sum(tensor_bytes(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return sum(map(tensor_bytes, value))
    return value.numel() * value.element_size() if torch.is_tensor(value) else 0


def storage(cache):
    fields = ["keys", "values", "conv_states", "recurrent_states"]
    amounts = {
        k: sum(tensor_bytes(getattr(layer, k, None)) for layer in cache.layers) for k in fields
    }
    if not amounts["keys"] or not amounts["values"]:
        raise ValueError("Missing full-attention cache tensors")
    return amounts


def publish(path, data):
    path.with_suffix(".tmp").write_text(json.dumps(data) + "\n")
    path.with_suffix(".tmp").replace(path)


def prepare_docs(model, tokenizer, salt):
    bank = {}
    sizes = {}
    for name in DOCS:
        tokens = segments(tokenizer, [name], "")[1]
        cache = forward(model, tokens).past_key_values
        key = (salt, digest(tokens))
        bank[key] = [
            (layer.keys.cpu().pin_memory(), layer.values.cpu().pin_memory())
            for layer in cache.layers
        ]
        sizes[name] = sum(storage(cache).values())
    return bank, sizes


def restore(model, cache, entry, keep, offset):
    # Qwen3 uses unscaled full-head RoPE. Its relative rotation by the document's
    # new offset composes with the rotation already present in each stored key.
    sample = entry[0][0]
    cos, sin = model.model.rotary_emb(
        torch.empty(1, device=model.device, dtype=torch.float32), ids([offset], model.device)
    )
    if cos.shape[-1] != sample.shape[-1]:
        raise ValueError("This probe requires full-head RoPE")
    moved = 0
    for index, (keys, values) in enumerate(entry):
        key = keys[:, :, :keep, :].to(model.device, non_blocking=True)
        value = values[:, :, :keep, :].to(model.device, non_blocking=True)
        moved += tensor_bytes(key) + tensor_bytes(value)
        first, second = key.float().chunk(2, dim=-1)
        shifted = key.float() * cos + torch.cat((-second, first), dim=-1) * sin
        cache.update(shifted.to(key.dtype), value, index)
    return moved


def generate(model, tokenizer, parts, bank, salt, mode):
    start = clock()
    restored_bytes = 0
    restore_s = 0
    reused = 0
    if mode == "joint":
        result = forward(model, sum(parts, []))
    else:
        cache = forward(model, parts[0]).past_key_values
        cursor = len(parts[0])
        for tokens in parts[1:-1]:
            keep = len(tokens) if mode == "independent" else len(tokens) * 3 // 4
            before = clock()
            restored_bytes += restore(model, cache, bank[salt, digest(tokens)], keep, cursor)
            restore_s += clock() - before
            reused += keep
            if keep < len(tokens):
                cache = forward(model, tokens[keep:], cache).past_key_values
            cursor += len(tokens)
        result = forward(model, parts[-1], cache)
    token = int(result.logits[0, -1].argmax())
    ttft = clock() - start
    output = []
    stops = {tokenizer.eos_token_id, tokenizer.convert_tokens_to_ids("<|im_end|>")}
    for i in range(CFG["output_tokens"]):
        if token in stops:
            break
        output.append(token)
        if i + 1 < CFG["output_tokens"]:
            result = forward(model, [token], result.past_key_values)
            token = int(result.logits[0, -1].argmax())
    elapsed = clock() - start
    return dict(
        answer=tokenizer.decode(output, skip_special_tokens=True),
        output_ids=output,
        ttft_s=ttft,
        elapsed_s=elapsed,
        reused=reused,
        input_tokens=sum(map(len, parts)),
        restore_s=restore_s,
        restored_bytes=restored_bytes,
    )


@torch.inference_mode()
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["generation", "hybrid"])
    parser.add_argument("revision")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    path = "/models/" + args.model
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    cls = AutoModelForCausalLM
    if args.model == "hybrid":
        from transformers import AutoModelForImageTextToText

        cls = AutoModelForImageTextToText
    model = (
        cls.from_pretrained(
            path,
            dtype=torch.bfloat16,
            attn_implementation="sdpa",
            local_files_only=True,
        )
        .to("cuda")
        .eval()
    )
    probe = segments(tokenizer, sorted(DOCS)[:4], "What is the signal color?")[1:-1]
    measurements = {}
    for n in [256, 1024, 2048]:
        cache = forward(model, sum(probe, [])[:n]).past_key_values
        measurements[n] = storage(cache)
        del cache
    publish(args.out / (args.model + "-state-bytes.json"), measurements)
    if args.model == "hybrid":
        if any(not m["recurrent_states"] or not m["conv_states"] for m in measurements.values()):
            raise ValueError("Missing hybrid recurrent state")
        return
    salt = namespace(args.revision, args.revision, "base", CFG["scope"])
    start = clock()
    bank, sizes = prepare_docs(model, tokenizer, salt)
    publish(
        args.out / "document-bank.json", dict(bytes=sizes, build_s=clock() - start, namespace=salt)
    )
    qs = questions()
    chosen = [q for q in qs if q["id"] % 9 in (0, 1, 3, 8)]
    modes = ["joint", "independent", "recompute-tail"]
    rows = []
    for repeat in range(CFG["repeats"]):
        for q in chosen:
            selected = select(q, "rag", CFG["scope"])
            for order, names in [("ranked", selected), ("reversed", list(reversed(selected)))]:
                parts = segments(tokenizer, names, q["text"])
                for mode in modes[repeat:] + modes[:repeat]:
                    row = generate(model, tokenizer, parts, bank, salt, mode)
                    rows.append(
                        dict(
                            qid=q["id"],
                            order=order,
                            docs=names,
                            mode=mode,
                            repeat=repeat,
                            **row,
                            **score(q, names, row["answer"]),
                        )
                    )
        publish(args.out / "document-restore.json", rows)
        print("Document restore repeat", repeat + 1, flush=True)


if __name__ == "__main__":
    main()
