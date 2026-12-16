"""The Phase 16 CPU suite needs neither a downloaded tokenizer nor an engine."""

import json
from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture
def ec(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import engine_contract

    return engine_contract


def test_equivalent_api_shapes_and_unsupported_inputs(ec):
    keys = dict(model="qwen", stream=True, temperature=0, max_tokens=12)
    content = "Check the café receipt."

    def encode(s):
        return list(s.encode())

    chat = dict(keys, messages=[{"role": "user", "content": content}])
    raw = dict(keys, prompt=ec.HEADER + content + ec.TRAILER)
    a = ec.translate(chat, encode)
    assert a == ec.translate(raw, encode)
    assert a.prompt != tuple(encode(content))
    for invalid in (
        dict(chat, prompt="double"),
        dict(raw, prompt=content),
        dict(chat, messages=[{"role": "user", "content": raw["prompt"]}]),
        dict(chat, stream=False),
        dict(chat, temperature=0.5),
        dict(chat, tools=[]),
        dict(chat, model="other"),
        dict(chat, stop="stop"),
    ):
        with pytest.raises(ValueError):
            ec.translate(invalid, encode)


def test_contract_pins_and_cache_scope(ec):
    req = ec.Generate((8, 11, 17), 3, 0, False)
    a = ec.Dispatch(req, "urgent", 500, "one")
    b = replace(a, request=replace(req, grammar=((3, 4), (3, 5))), tier="regular")
    assert a != b and a.prefix_key(2) == b.prefix_key(2)
    assert a.prefix_key(2) != replace(a, scope="two").prefix_key(2)
    assert ec.Dispatch.load(b.dump()) == b
    for change in (
        dict(version=2),
        dict(revision="other"),
        dict(template="v2"),
        dict(tokenizer="other"),
        dict(prompt=(1, True)),
        dict(prompt=(ec.VOCAB,)),
        dict(max_tokens=0),
        dict(grammar=((1,), (1, 2))),
        dict(grammar=((1,), (1,))),
    ):
        with pytest.raises(ValueError):
            replace(req, **change)
    for field in ("grammar", "revision", "temperature", "ignore_eos"):
        raw = json.loads(b.dump())
        del raw["request"][field]
        with pytest.raises(ValueError):
            ec.Dispatch.load(json.dumps(raw))


def test_grammar_masks_each_step_and_cannot_be_silently_dropped(ec):
    req = ec.Generate((5,), 3, 0, False, ((2, 3, 9), (2, 4, 8)))
    assert req.allowed(()) == {2}
    assert req.allowed((2,)) == {3, 4}
    assert req.allowed((2, 3)) == {9}
    assert req.allowed((2, 3, 9)) == set()
    stream = ec.Stream(req)
    stream.append(0, [2])
    with pytest.raises(ValueError, match="Incomplete grammar"):
        stream.finish(1, 1)
    with pytest.raises(ValueError, match="Out-of-grammar"):
        stream.append(1, [3, 8])
    assert stream.ids == [2]
    stream.append(1, [4, 8])
    assert stream.finish(1, 3) == (2, 4, 8)
    for engine in ("sglang", "vllm"):
        with pytest.raises(ValueError, match="grammar"):
            ec.adapter(engine, req)
    one = replace(req, grammar=((7,), (6,)), max_tokens=1)
    assert ec.adapter("vllm", one)["allowed_token_ids"] == [7, 6]


def test_stream_duplicate_gap_truncation_and_terminal(ec):
    req = ec.Generate((19, 20), 3, 0, True)
    stream = ec.Stream(req)
    stream.append(0, [1, 2])
    for pos, delta in [(0, [1, 2]), (3, [3]), (2, []), (2, [3, 4])]:
        with pytest.raises(ValueError):
            stream.append(pos, delta)
    with pytest.raises(ValueError, match="Truncated"):
        stream.finish(2, 2)
    stream.append(2, [3])
    for prompt, count in [(1, 3), (2, 2)]:
        with pytest.raises(ValueError):
            stream.finish(prompt, count)
    assert stream.finish(2, 3) == (1, 2, 3)
    with pytest.raises(ValueError):
        stream.finish(2, 3)
    with pytest.raises(ValueError):
        stream.append(3, [4])


def test_offline_probe_paths_and_sampling_metadata(ec):
    import contract_replay

    req = ec.Generate(tuple(range(80)), 3, 0, False)
    job = ec.Dispatch(req, "regular", 500, "one")
    row = contract_replay.measure("fixture", {"model": "qwen"}, job)
    assert row["tokens"] == 80 and row["ids_uint32_bytes"] == 320
    checks = list(contract_replay.constraints(job, ["read", "write"], lambda s: list(s.encode())))
    assert [r["grammar"] for r in checks] == ["choice", "object", "tool"]
    assert all(r["alternatives"] == 2 and r["negative_steps"] >= 2 for r in checks)
