import json
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def cases(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import residency_cases

    return residency_cases


def test_arrivals_labels_and_quiet_periods(cases):
    def encode(text):
        return [ord(c) for c in text] if len(text) < 3 else [hash(s) for s in text.split()]

    for seed in cases.SEEDS:
        for length in (2048, 4096, 8192):
            plain = cases.synthetic(encode, seed, length, False)
            charged = cases.synthetic(encode, seed, length, True)
            assert plain == [r for r in charged if r["role"] != "refresh"]
            assert len(plain) == 15 and len(charged) == 18
            assert [r["at"] for r in plain if r["role"] == "hot"] == [0, 2, 5, 12, 19, 19.25]
            assert len({cases.digest(r["ids"][:64]) for r in charged}) == 10
            assert len({cases.digest(r["ids"]) for r in charged}) == 18
            assert all(
                r["ids"][:length] == plain[0]["ids"][:length]
                for r in charged
                if r["role"] != "other"
            )
            assert sum(len(r["ids"]) - 32 for r in plain if r["role"] == "other") == 80 * 1024


def test_public_blocks_and_seed_isolation(cases, tmp_path):
    data = [dict(at=0, size=6166, outputs=3, blocks=[*range(12), i + 100]) for i in range(5)]
    data[0]["blocks"][2] = 42
    a = cases.replay(data, 1701, False)
    b = cases.replay(data, 1702, True)
    assert a[0]["ids"][:1024] == a[1]["ids"][:1024]
    assert a[0]["ids"][1024:1536] != a[1]["ids"][1024:1536]
    assert a[1]["ids"][:6144] == a[2]["ids"][:6144] != b[1]["ids"][:6144]
    assert a[0]["role"] == "other" and a[1]["role"] == "hot"
    assert b[-1]["role"] == "refresh" and b[-1]["ids"][:6144] == b[1]["ids"][:6144]
    (tmp_path / "bad").write_text("[]")
    with pytest.raises(ValueError, match="revision"):
        cases.transform(tmp_path / "bad")


def test_block_coverage_duplicate_retirement_and_release(cases, tmp_path):
    from residency_pool import install

    blocks = [SimpleNamespace(block_id=i, is_null=False, block_hash=i, ref_cnt=1) for i in range(3)]

    class Pool:
        num_gpu_blocks = 4

        def cache_full_blocks(self, *args):
            pass

        def get_num_free_blocks(self):
            return sum(not b.ref_cnt for b in blocks)

        def touch(self, items):
            for b in items:
                b.ref_cnt += 1

        def free_blocks(self, items):
            for b in items:
                b.ref_cnt -= 1

        def _maybe_evict_cached_block(self, block):
            return block.block_hash is not None

        def reset_prefix_cache(self):
            return True

    install(Pool, tmp_path)
    pool = Pool()
    request = SimpleNamespace(prompt_token_ids=list(range(160)))
    target = dict(length=128, protect=True, sha=cases.digest(list(range(128))))
    control = tmp_path / "target.json"
    control.write_text(json.dumps(target))
    assert pool.reset_prefix_cache()
    pool.cache_full_blocks(request, blocks, 0, 1, 64)
    assert blocks[0].ref_cnt == 1
    with pytest.raises(ValueError, match="coverage"):
        pool.cache_full_blocks(request, [blocks[0]] * 2, 0, 2, 64)
    for _ in range(2):
        pool.cache_full_blocks(request, blocks, 0, 2, 64)
    assert [b.ref_cnt for b in blocks] == [2, 2, 1]
    control.write_text("null")
    with pytest.raises(ValueError, match="active"):
        pool.reset_prefix_cache()
    pool.free_blocks(blocks)
    pool._maybe_evict_cached_block(blocks[2])
    blocks[2].block_hash = None
    pool._maybe_evict_cached_block(blocks[2])
    assert pool.reset_prefix_cache() and pool.reset_prefix_cache()
    record = json.loads((tmp_path / "pool.jsonl").read_text())
    assert (record["held"], record["evicted"], record["free_after"]) == (2, 1, 3)
    assert all(b.ref_cnt == 0 for b in blocks)


def counter_text(requests, computed, local, remote):
    return f"""vllm:request_success_total {requests}
vllm:generation_tokens_total {requests * 2}
vllm:request_generation_tokens_sum {requests * 2}
vllm:request_prefill_kv_computed_tokens_sum {computed}
vllm:prefix_cache_hits_total {local}
vllm:external_prefix_cache_hits_total {remote}
vllm:prompt_tokens_by_source_total{{source="local_compute"}} {computed}
vllm:prompt_tokens_by_source_total{{source="local_cache_hit"}} {local}
vllm:prompt_tokens_by_source_total{{source="external_kv_transfer"}} {remote}
vllm:num_preemptions_total 0"""


def test_queue_deadline_failure_and_refresh_cost(cases):
    from residency_report import score, summary

    before = counter_text(1, 128, 0, 0)
    after = counter_text(2, 160, 512, 1536)
    response = dict(
        ok=True,
        events=[dict(ids=[1], ms=50), dict(ids=[2], ms=65)],
        usage=dict(
            prompt_tokens=2080, completion_tokens=2, prompt_tokens_details=dict(cached_tokens=2048)
        ),
    )
    row = dict(
        name="high",
        at=1,
        role="hot",
        sent=5.95,
        end=6.1,
        response=response,
        prompt=2080,
        outputs=2,
        label="A",
        first="A",
    )
    hit = score(row, before, after)
    assert hit["useful"] == 1 and hit["local"] == 512 and hit["remote"] == 1536
    assert hit["gaps"] == pytest.approx([0.015])
    delayed = score(dict(row, sent=5.96), before, after)
    assert delayed["useful"] == 0 and delayed["valid"] == 1
    failed = score(dict(row, response={"ok": False}), before, before)
    refresh = score(dict(row, role="refresh"), before, after)
    assert refresh["useful"] == 0 and refresh["computed"] == 32
    result = summary(
        [dict(items=[dict(r, gpu=0) for r in (hit, delayed, failed, refresh)], seconds=10)], "all"
    )
    assert result["offers"] == 3 and result["fraction"] == 1 / 3 and result["rate"] == 0.1
    with pytest.raises(ValueError, match="Usage"):
        score(row, before, counter_text(2, 160, 512, 1280))
    with pytest.raises(ValueError, match="disagreement"):
        score(row, before, after.replace("hits_total 512", "hits_total 0"))


def test_drift_and_missing_release_evidence(cases):
    from residency_report import check_offers, check_pool

    tag = "synthetic-1701-2048"
    with pytest.raises(ValueError, match="duplicate"):
        check_offers("native", tag, [])
    target = dict(tag=tag, length=2048, protect=True)
    probe = dict(
        ok=True,
        usage=dict(
            prompt_tokens_details=dict(cached_tokens=0), prompt_tokens=2080, completion_tokens=1
        ),
    )
    group = dict(target=target, rows=[dict(role="hot", prompt=2080)], probe=probe)
    pool = dict(target=target, held=32, free_before=480, free_after=512, blocks=513, evicted=50)
    assert check_pool("hold", tag, group, pool) == 2080
    with pytest.raises(ValueError, match="Reservation"):
        check_pool("hold", tag, group, dict(pool, held=31))
    with pytest.raises(ValueError, match="eviction"):
        check_pool("hold", tag, group, dict(pool, evicted=0))
    probe["usage"]["prompt_tokens_details"]["cached_tokens"] = 64
    with pytest.raises(ValueError, match="release"):
        check_pool("hold", tag, group, pool)


def test_scheduler_suffix_is_distinct_from_interior_loss(cases):
    from residency_report import check_steps

    steps = [(0, 1, 2048, 0, 0), (1, 1, 32, 0, 0), (2, 0, 0, 1, 1), (3, 1, 32, 0, 0)]
    assert check_steps(steps, [(2080, 2), (32, 3)]) == 2115
    with pytest.raises(ValueError, match="Scheduler mismatch"):
        check_steps([steps[0], *steps[2:]], [(2080, 2), (32, 3)])
    with pytest.raises(ValueError, match="Missing"):
        check_steps(steps[:2], [(2080, 2), (32, 3)])


def test_recovery_only_accepts_unstarted_arms(cases, tmp_path, monkeypatch):
    import residency_report as report

    root, off, mp = [tmp_path / name for name in ("initial", "off", "mp")]
    calls = []
    monkeypatch.setattr(
        report,
        "verify_archive",
        lambda folder, expected_exit=0: calls.append((folder, expected_exit)),
    )
    for folder, arm in ((root, "lmcache"), (off, "old-off"), (mp, "lmcache")):
        (folder / arm).mkdir(parents=True)
        for file in ("model.sha256", "model-config.json", "gpu.txt", "residency-window.json"):
            (folder / file).write_text(file)
    failure = root / "lmcache"
    (failure / "engine.log").write_text(
        "enable_extensible_kv_cache conflicts with kv_cache_memory_bytes"
    )
    layout = report.archive_layout(root, [off, mp])
    assert calls == [(root, 1), (off, 0), (mp, 0)]
    assert layout["hold"] == root and layout["old-off"] == off and layout["lmcache"] == mp
    with pytest.raises(ValueError, match="wrong arm"):
        report.archive_layout(root, [off, off])
    (mp / "model.sha256").write_text("drift")
    with pytest.raises(ValueError, match="Unmatched"):
        report.archive_layout(root, [off, mp])
    (failure / "pool.jsonl").touch()
    with pytest.raises(ValueError, match="replace"):
        report.archive_layout(root, [off, mp])


def test_host_coverage_separates_chunk_overlap(cases):
    from residency_report import host_overlap

    counters = dict(num_chunks_loaded=18, lookup_hit_l1_tokens=4608)
    items = [dict(local=4032, remote=64), dict(local=4032, remote=4160), dict(local=64, remote=0)]
    assert host_overlap(items, counters) == 384
    with pytest.raises(ValueError, match="host reads"):
        host_overlap(items, dict(counters, num_chunks_loaded=17))
