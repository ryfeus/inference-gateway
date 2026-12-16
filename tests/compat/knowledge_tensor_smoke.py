"""Opt-in offline tensor checks using tiny randomly initialized Qwen models."""

import torch
from knowledge_restore import forward, restore, storage
from transformers import (
    DynamicCache,
    Qwen3_5Config,
    Qwen3_5ForConditionalGeneration,
    Qwen3_5TextConfig,
    Qwen3_5VisionConfig,
    Qwen3Config,
    Qwen3ForCausalLM,
)

cfg = Qwen3Config(
    vocab_size=81,
    hidden_size=64,
    intermediate_size=96,
    num_hidden_layers=2,
    num_attention_heads=4,
    num_key_value_heads=2,
    head_dim=16,
)
torch.manual_seed(517)
m = Qwen3ForCausalLM(cfg).eval()
tok = torch.tensor([[12, 18, 36, 5]])
with torch.inference_mode():
    origin = forward(m, tok[0].tolist()).past_key_values
    raw = [(layer.keys, layer.values) for layer in origin.layers]
    for offset in (0, 9, 1093):
        shifted = DynamicCache(config=cfg)
        moved = restore(m, shifted, raw, tok.shape[1], offset)
        direct = m(
            input_ids=tok,
            position_ids=torch.arange(offset, offset + tok.shape[1])[None],
            use_cache=True,
        ).past_key_values
        assert moved == sum(storage(direct).values())
        for a, b in zip(shifted.layers, direct.layers, strict=True):
            torch.testing.assert_close(a.keys, b.keys, atol=1e-4, rtol=2e-4)
            torch.testing.assert_close(a.values, b.values, atol=1e-4, rtol=2e-4)
        print("Verified relocated K/V directly at offset", offset, "bytes", moved)
text = Qwen3_5TextConfig(
    vocab_size=81,
    hidden_size=64,
    intermediate_size=96,
    num_hidden_layers=2,
    num_attention_heads=4,
    num_key_value_heads=2,
    head_dim=16,
    linear_key_head_dim=16,
    linear_value_head_dim=16,
    linear_num_key_heads=2,
    linear_num_value_heads=4,
    layer_types=["linear_attention", "full_attention"],
)
vision = Qwen3_5VisionConfig(
    depth=1,
    hidden_size=32,
    intermediate_size=64,
    num_heads=4,
    out_hidden_size=64,
    deepstack_visual_indexes=[],
)
hybrid = Qwen3_5ForConditionalGeneration(
    Qwen3_5Config(text_config=text, vision_config=vision)
).eval()
with torch.inference_mode():
    a = storage(forward(hybrid, [1, 2, 3, 4]).past_key_values)
    b = storage(forward(hybrid, [1, 2, 3, 4] * 2).past_key_values)
    assert a["keys"] * 2 == b["keys"] and a["values"] * 2 == b["values"]
    assert a["recurrent_states"] == b["recurrent_states"] > 0
    assert a["conv_states"] == b["conv_states"] > 0
    print("Hybrid state breakdown validated at two lengths", a, b)
