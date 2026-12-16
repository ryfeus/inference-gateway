import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture
def cases(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import pressure_cases

    return pressure_cases


def test_natural_pressure_trace_and_labels(cases):
    events = list(cases.trace())
    assert events == list(cases.trace()) and len(events) == 360
    assert Counter(r[2] for r in events) == {"set": 264, "hot": 66, "cold": 30}
    assert len({r[3] for r in events if r[2] == "cold"}) == 30
    for phase, size in enumerate(cases.CFG["working_sets"]):
        for sweep in range(3):
            assert [k for p, s, c, k in events if (p, s, c) == (phase, sweep, "set")] == list(
                range(size)
            )

    def encode(text):
        return text.split()

    a = cases.labeled(encode, 64, 101, 1)
    b = cases.labeled(encode, 64, 101, 2)
    assert len(a[0]) == 64 and len(b[1]) == 32
    assert a[0] == b[0] and a[1] != b[1] and a[2] == b[2]
    with pytest.raises(ValueError, match="budget"):
        cases.labeled(encode, 1, 101, 1)


def test_original_batch_hashes_and_focal_control(cases):
    history = json.loads(Path("experiments/phase2-output-hashes.json").read_text())
    differences = 0
    for name, ids in cases.historical():
        group = history[name]
        assert [cases.digest(x) for x in ids] == group["inputs"]
        for mode in ["native", "lmcache"]:
            differences += sum(x != y for x, y in zip(group["off"], group[mode], strict=True))
    assert differences == 13
    shapes = dict(cases.shapes())
    target = shapes["alone"][0]
    assert all(batch.count(target) == 1 for batch in shapes.values())
    assert shapes["equal"] == list(reversed(shapes["reversed"]))
    assert len({len(x) for x in shapes["ragged"]}) == 4
    assert all(len(x) == len(target) for x in shapes["padded"])


def test_byte_identity_and_incomplete_publication(cases, tmp_path):
    from cache_tiers import check_manifest, identity, publish

    payload = b"abcdefgh"
    expected = identity([11, 12], (2, 2))
    publish(tmp_path, expected, memoryview(payload))
    meta = json.loads((tmp_path / "manifest.json").read_text())
    sha = hashlib.sha256(payload).hexdigest()
    check_manifest(meta, expected, len(payload), sha)
    for key, value in [
        ("revision", "different"),
        ("shape", [4]),
        ("prompt", "other"),
        ("bytes", 4),
        ("checksum", "different"),
        ("dtype", "fp8"),
        ("scope", "new"),
    ]:
        with pytest.raises(ValueError):
            check_manifest(dict(meta, **{key: value}), expected, len(payload), sha)
    with pytest.raises(ValueError):
        check_manifest(meta, expected, len(payload), hashlib.sha256(payload[::-1]).hexdigest())


def test_scheduled_tokens_separate_from_evictions(cases):
    from pressure_report import delta, iterations, work

    metrics = 'vllm:kv_block_lifetime_seconds_count{engine="0"} '
    assert delta(metrics + "3", metrics + "10", "kv_block_lifetime_seconds_count") == 7
    assert delta("", metrics + "3", "kv_block_lifetime_seconds_count") is None
    with pytest.raises(ValueError, match="Decreasing"):
        delta(metrics + "3", metrics + "1", "kv_block_lifetime_seconds_count")
    steps = iterations(
        "Iteration(73): 1 context requests, 32 context tokens, "
        "0 generation requests, 0 generation tokens\n"
        "Iteration(74): 0 context requests, 0 context tokens, "
        "1 generation requests, 1 generation tokens"
    )
    assert work(dict(requests=1, computed_prefill_tokens=32, output_tokens=2), steps) == dict(
        context=32, decode=1, extra=0, max_batch=1
    )
    assert work(dict(requests=1, computed_prefill_tokens=16, output_tokens=2), steps)["extra"] == 16
    with pytest.raises(ValueError, match="Incomplete"):
        work(dict(requests=1, computed_prefill_tokens=64, output_tokens=2), steps)


def test_curve_preserves_cold_misses_and_quality(cases):
    from pressure_report import pressure

    data = {}
    for mode in cases.CURRENT:
        seen = set()
        data[mode] = {}
        for p, _size in enumerate(cases.CFG["working_sets"]):
            for s in range(3):
                rows = []
                for stage, sweep, c, k in cases.trace():
                    if (stage, sweep) != (p, s):
                        continue
                    label = cases.CODES[(7 * k + 1) % 4]
                    cached = 1024 if mode != "off" and k in seen else 0
                    usage = dict(
                        prompt_tokens=1056, prompt_tokens_details={"cached_tokens": cached}
                    )
                    wrong = mode == "fp8" and c == "hot"
                    rows.append(
                        dict(
                            sha=str(k),
                            item=k,
                            category=c,
                            label=label,
                            usage=usage,
                            text="?" if wrong else label,
                            output=[int(wrong)],
                            ttft_ms=35 if cached else 170,
                        )
                    )
                    seen.add(k)
                hits = sum(r["usage"]["prompt_tokens_details"]["cached_tokens"] for r in rows)
                computed = len(rows) * 1056 - hits
                data[mode]["pressure", f"{p}-{s}"] = dict(
                    rows=rows,
                    seconds=1,
                    evicted=len(rows) if mode != "off" else 0,
                    blocks=4096,
                    requests=len(rows),
                    preemptions=0,
                    context=computed,
                    decode=0,
                    extra=0,
                    local_hit_tokens=hits,
                    api_cached_tokens=hits,
                    computed_prefill_tokens=computed,
                )
    summary = pressure(data)
    assert len(summary) == 15
    off, bf16, fp8 = summary[0::5]
    assert off["first_use"] == 4 and off["repeat_misses"] == 11
    assert bf16["correct_on_time"] == 11 and fp8["correct_on_time"] == 8
    assert fp8["changed"] == 3
    assert summary[-1]["first_use"] == 0
    data["fp8"]["pressure", "0-0"]["rows"][0]["sha"] = "wrong"
    with pytest.raises(ValueError, match="Unmatched"):
        pressure(data)


def test_block_recycling_excludes_incomplete_tails(cases):
    from pressure_report import pressure_retirements, scheduled_group

    # Four warm blocks plus sixteen full blocks and one uncacheable suffix.
    assert pressure_retirements(288, 1, 1, 1056, 4) == (0, 20)
    assert pressure_retirements(288, 17, 1, 1056, 286) == (16, 286)
    with pytest.raises(ValueError, match="recycling"):
        pressure_retirements(288, 16, 1, 1056, 286)
    steps = [(0, 1, 2048, 0, 0), (1, 1, 2048, 0, 0), (2, 1, 16, 0, 0), (3, 1, 32, 0, 0)]
    stats = dict(requests=1, output_tokens=1, computed_prefill_tokens=4112)
    assert scheduled_group(steps, 0, stats, "prime", False) == (steps[:3], 3)
    with pytest.raises(ValueError, match="Missing pressure"):
        scheduled_group([], 0, stats, "pressure", True)
    stats["output_tokens"] = 32
    assert scheduled_group(steps, 3, stats, "shape", True) == ([], 4)
    with pytest.raises(ValueError, match="Decode boundary"):
        scheduled_group(steps, 3, stats, "shape", False)


def test_retry_keeps_independent_arms_and_rejects_version_drift(cases, tmp_path):
    from pressure_report import sources

    retry = tmp_path / "retry"
    retry.mkdir()
    (tmp_path / "host.log").write_text("Failed old-off\n")
    (retry / "exit-code.txt").write_text("0\n")
    for directory in (tmp_path, retry):
        for name in ("model-config.json", "tokenizer.sha256", "old-version.txt"):
            (directory / name).write_text("same")
    args = [("old-off", retry)]
    paths = sources(tmp_path, args)
    assert paths["old-native"] == tmp_path and paths["old-off"] == retry
    with pytest.raises(ValueError, match="Duplicate"):
        sources(tmp_path, args * 2)
    with pytest.raises(ValueError, match="did not fail"):
        sources(tmp_path, [("old-native", retry)])
    (retry / "old-version.txt").write_text("other")
    with pytest.raises(ValueError, match="version mismatch"):
        sources(tmp_path, args)


def test_arm_settings_require_matched_precision_and_scheduler(cases):
    from pressure_report import check_config

    cache = dict(
        enable_prefix_caching=True,
        kv_cache_memory_bytes=cases.CFG["kv_bytes"],
        block_size=64,
        cache_dtype="fp8",
    )
    scheduler = dict(max_num_batched_tokens=2048, enable_chunked_prefill=True, max_num_seqs=16)
    config = dict(
        cache_config=cache,
        model_config=dict(dtype="torch.bfloat16", max_model_len=8448, enforce_eager=True),
        scheduler_config=scheduler,
    )
    check_config(config, "fp8")
    with pytest.raises(ValueError, match="engine settings"):
        check_config(config, "bf16")
    cache["cache_dtype"] = "auto"
    check_config(config, "bf16")
    scheduler["max_num_batched_tokens"] = 4096
    with pytest.raises(ValueError, match="engine settings"):
        check_config(config, "bf16")
