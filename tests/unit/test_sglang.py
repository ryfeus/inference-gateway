import asyncio
import csv
import json
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def sg(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import sglang_trial

    return sglang_trial


def test_matching_cache_and_class_inputs(sg):
    def encode(text):
        return text.split()

    groups = list(sg.pressure_inputs(encode))
    assert len(groups) == 15 and sum(len(items) for _, _, items in groups) == 360
    assert all(len(ids) == 1056 for _, _, items in groups for ids, *_ in items)
    rows = list(sg.restore_inputs(encode, 0))
    assert rows[0][1][:4096] == rows[-1][1][:4096]
    assert rows[0][1] != rows[-1][1] and len({tuple(r[1][:4096]) for r in rows}) == 6
    with Path("results/2026-12-09-l4-scheduling/requests.csv").open() as f:
        archived = {
            (int(r["repeat"]), int(r["seq"])): r
            for r in csv.DictReader(f)
            if r["policy"] == "native-prefix"
        }
    for rep in range(3):
        for r in sg.schedule.requests(rep):
            ref = archived.pop((rep, r["seq"]))
            assert r["sha256"] == ref["sha256"] and r["arrival"] == float(ref["arrival_s"])
            assert r["output"] == int(ref["output"])
    assert not archived


def test_incremental_stream_and_priority(sg):
    async def replay(deltas, done=True):
        def respond(request):
            payload = json.loads(request.content)
            assert payload["input_ids"] == [6, 7] and payload["priority"] == 0
            assert payload["sampling_params"]["ignore_eos"]
            chunks = []
            for i, ids in enumerate(deltas):
                terminal = i == len(deltas) - 1
                meta = dict(
                    prompt_tokens=2,
                    completion_tokens=2,
                    finish_reason={"type": "length"} if terminal else None,
                )
                chunks.append(json.dumps(dict(meta_info=meta, output_ids=ids)))
            if done:
                chunks.append("[DONE]")
            return httpx.Response(200, text="".join(f"data: {part}\n\n" for part in chunks))

        counts = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            row = await sg.generate(client, [6, 7], 2, priority=0, observed=counts.append)
        return row, counts

    row, counts = asyncio.run(replay([[4], [5]]))
    assert counts == [1, 1] and [e["ids"] for e in row["events"]] == [[4], [5]]
    assert "priority" not in sg.native([1], 2)
    with pytest.raises(ValueError, match="Output length"):
        asyncio.run(replay([[4], [4, 5]]))
    with pytest.raises(ValueError, match="Incomplete"):
        asyncio.run(replay([[4, 5]], False))


def test_only_attributed_cache_hits_and_complete_outputs(sg):
    from sglang_report import hits, output

    meta = dict(
        cached_tokens=1024,
        cached_tokens_details={"device": 384, "host": 640},
        prompt_tokens=1056,
        completion_tokens=1,
        finish_reason={"type": "length"},
    )
    row = dict(meta=meta, events=[dict(ms=44, ids=[17])], ttft_ms=44, latency_ms=45)
    assert hits(row) == (384, 640)
    assert output(row, 1056, 1) == [17]
    with pytest.raises(ValueError, match="Invalid delivery"):
        output(dict(row, ttft_ms=42), 1056, 1)
    meta["cached_tokens_details"] = {"device": 384}
    with pytest.raises(ValueError, match="Unattributed"):
        hits(row)
    meta["finish_reason"] = {"type": "abort"}
    with pytest.raises(ValueError, match="Incomplete"):
        output(row, 1056, 1)


def test_archive_integrity_and_unlisted_evidence(sg, tmp_path):
    from sglang_report import sha, verify

    payload = tmp_path / "trace.json"
    payload.write_text("[]")
    manifest = tmp_path / "SHA256SUMS"
    line = f"{sha(payload)}  ./trace.json\n"
    manifest.write_text(line)
    verify(tmp_path, sha(manifest))
    manifest.write_text(line + line)
    with pytest.raises(ValueError, match="Duplicate"):
        verify(tmp_path)
    manifest.write_text(line)
    payload.write_text("[1]")
    with pytest.raises(ValueError, match="checksum"):
        verify(tmp_path)
    payload.write_text("[]")
    (tmp_path / "unexpected").touch()
    with pytest.raises(ValueError, match="Unverified"):
        verify(tmp_path)


def test_phase10_burst_holds_arrivals_for_all_four_streams(sg, monkeypatch, tmp_path):
    class Tokenizer:
        def apply_chat_template(self, *args, **kwargs):
            return "chat"

        def encode(self, *args, **kwargs):
            return [42] * 112

    async def run():
        counts = []
        arrivals = []
        released = asyncio.Event()

        async def snapshot(*args):
            pass

        async def generate(client, ids, count, *, observed):
            if observed:
                i = len(counts)
                counts.append(23)
                observed(23)
                for _ in range(i + 1):
                    await asyncio.sleep(0)
                counts[i] += 1
                observed(1)
                await released.wait()
            else:
                arrivals.append(list(counts))
                released.set()
            return {}

        monkeypatch.setattr(sg, "generate", generate)
        monkeypatch.setattr(sg, "snapshot", snapshot)
        await asyncio.wait_for(sg.wave(None, tmp_path, Tokenizer(), 0, "mixed"), timeout=3)
        assert arrivals == [[24] * 4] * 4

    asyncio.run(run())


def test_pressure_server_counter_reconciliation(sg, tmp_path):
    import gzip

    from sglang_report import pressure_counters

    def emit(key, rows):
        with gzip.open(tmp_path / f"{key}.prom.gz", "wt") as f:
            f.write("\n".join(f"sglang:{k} {v}" for k, v in rows.items()))

    emit("before", {"prompt_tokens_total": 288, "generation_tokens_total": 1})
    emit(
        "pressure-0-2",
        {
            "prompt_tokens_total": 288 + 2 * 1056,
            "generation_tokens_total": 3,
            'cached_tokens_total{cache_source="device"}': 512,
            'cached_tokens_total{cache_source="host"}': 512,
            "evicted_tokens_total": 1024,
        },
    )
    assert pressure_counters(tmp_path, 0, 2, dict(device=512, host=512)) == 1024
    with pytest.raises(ValueError, match="device"):
        pressure_counters(tmp_path, 0, 2, dict(device=1024, host=0))


def test_class_tail_matches_phase4_repeat_aggregation(sg):
    from sglang_report import repeat_p95

    rows = [
        dict(repeat=repeat, ttft_s=delay)
        for repeat, limit in enumerate((10, 20, 100))
        for delay in (0, limit)
    ]
    assert repeat_p95(rows) == pytest.approx(19)
    with pytest.raises(ValueError, match="Incomplete repeats"):
        repeat_p95(rows[:-1])
