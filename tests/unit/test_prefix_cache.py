import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import prefix_cache

    return prefix_cache


def test_exact_prefix_and_distinct_suffix(runner):
    for size in runner.CFG["prefix_tokens"]:
        a = runner.tokens(size, 0, 0)
        b = runner.tokens(size, 0, 1)
        assert len(a) == size + runner.CFG["suffix_tokens"]
        assert len(a) + runner.CFG["output_tokens"] <= runner.CFG["max_model_len"]
        assert a[:size] == b[:size] and a[size] != b[size]
        assert a[:64] != runner.tokens(size, 1, 0)[:64]
        assert a == runner.tokens(size, 0, 0)


async def run_simulated_mode(runner, tmp_path, mode):
    gpu, host = set(), set()
    stats = dict(
        request_success_total=0,
        prefix_cache_hits_total=0,
        external_prefix_cache_hits_total=0,
        request_prefill_kv_computed_tokens_sum=0,
        num_preemptions_total=0,
    )

    def serve(request):
        path = request.url.path
        if path == "/metrics":
            metrics = (
                ""
                if request.url.port == 8003
                else "\n".join(f"vllm:{k} {v}" for k, v in stats.items())
            )
            return httpx.Response(200, text=metrics)
        if path == "/reset_prefix_cache":
            assert request.url.params["reset_external"] == "false"
            gpu.clear()
            return httpx.Response(200)
        assert path == "/v1/completions"
        payload = json.loads(request.content)
        p = payload["prompt"]
        key = tuple(p[:-16])
        local = len(key) if key in gpu else 0
        external = len(key) if not local and key in host else 0
        if mode != "off":
            gpu.add(key)
        if mode == "lmcache":
            host.add(key)
        stats["request_success_total"] += 1
        stats["prefix_cache_hits_total"] += local
        stats["external_prefix_cache_hits_total"] += external
        stats["request_prefill_kv_computed_tokens_sum"] += len(p) - local - external
        tok = [int(hashlib.sha256(request.content).hexdigest()[:6], 16)] * payload["max_tokens"]
        events = [
            dict(choices=[dict(text=" ok", token_ids=tok)]),
            dict(
                choices=[],
                usage=dict(
                    prompt_tokens=len(p),
                    completion_tokens=len(tok),
                    prompt_tokens_details={"cached_tokens": local + external},
                ),
            ),
        ]
        stream = "".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, text=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        await runner.run(client, tmp_path, mode)


def test_measure_and_compare_streams(runner, tmp_path, monkeypatch):
    from prefix_cache_report import attributed, comparisons, kv_bytes

    monkeypatch.delenv("ARTIFACT_URI", raising=False)
    monkeypatch.setitem(runner.CFG, "prefix_tokens", [512])
    monkeypatch.setitem(runner.CFG, "repeats", 1)
    # Emulate tier counters and streamed output, including a GPU-only reset.
    for mode in runner.MODES:
        asyncio.run(run_simulated_mode(runner, tmp_path, mode))
    rows = comparisons(tmp_path)
    assert len(rows) == 12
    assert all(g["tier_verified"] and g["matching_outputs"] == g["requests"] for g in rows)
    probe = next(g for g in rows if g["mode"] == "lmcache" and g["stage"] == "probe")
    assert probe["external_hit_tokens"] == 512 and probe["computed_prefill_tokens"] == 16
    assert probe["host_dma_seconds"] is None
    for external in (None, 0, 256):
        assert not attributed({**probe, "external_hit_tokens": external})
    assert not attributed({**probe, "local_hit_tokens": 512, "external_hit_tokens": 0})
    assert kv_bytes(dict(num_hidden_layers=36, num_key_value_heads=8, head_dim=128)) == 147456
    file = tmp_path / "lmcache/p512-r0-probe/requests.json"
    requests = json.loads(file.read_text())
    requests[0]["input_sha256"] = "unmatched"
    file.write_text(json.dumps(requests))
    with pytest.raises(ValueError, match="Unmatched prompts"):
        comparisons(tmp_path)


def test_identify_missing_and_reset_counters(runner):
    before = 'vllm:prefix_cache_hits_total{model_name="qwen"} 100'
    after = 'vllm:prefix_cache_hits_total{model_name="qwen"} 0'
    row = dict(usage=dict(prompt_tokens=16, completion_tokens=32), ttft_ms=100)
    metrics = runner.stage_metrics(before, after, [row])
    assert metrics["local_hit_tokens"] is None
    assert metrics["external_hit_tokens"] is None
    assert metrics["api_cached_tokens"] is None


def test_lmcache_host_metrics_use_window_deltas(runner):
    def snapshot(count, rate_sum, evictions, hits):
        return "\n".join(
            [
                f'lmcache_mp_l0_l1_load_throughput_GB_per_second_count{{device="cuda:0"}} {count}',
                f'lmcache_mp_l0_l1_load_throughput_GB_per_second_sum{{device="cuda:0"}} {rate_sum}',
                f'lmcache_mp_l1_evicted_chunks_total{{l1_tag="_default"}} {evictions}',
                f'lmcache_mp_lookup_hit_l1_tokens_total{{model_name="qwen"}} {hits}',
            ]
        )

    row = dict(usage=dict(prompt_tokens=4112, completion_tokens=32), ttft_ms=108.6)
    metrics = runner.stage_metrics(snapshot(2, 20, 5, 8192), snapshot(3, 33.2, 12, 12288), [row])
    assert metrics["host_load_gbps_mean"] == pytest.approx(13.2)
    assert metrics["host_evicted_chunks"] == 7
    assert metrics["host_tier_hit_tokens"] == 4096
    assert metrics["host_dma_seconds"] is None
