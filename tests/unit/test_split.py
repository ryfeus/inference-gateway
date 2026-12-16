import asyncio
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def split(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import split_trial

    return split_trial


def test_split_protocol(split):
    calls = []

    def serve(req):
        data = json.loads(req.content)
        calls.append((req.headers["x-request-id"], data))
        if len(calls) == 1:
            assert data["max_tokens"] == 1 and not data["stream"]
            assert data["kv_transfer_params"]["do_remote_decode"]
            return httpx.Response(
                200,
                json=dict(
                    choices=[dict(token_ids=[72])],
                    usage=dict(prompt_tokens=2),
                    kv_transfer_params=dict(
                        do_remote_prefill=True, remote_block_ids=[1], remote_engine_id="producer"
                    ),
                ),
            )
        assert data["prompt"] == [10, 20, 72] and data["max_tokens"] == 2
        assert data["kv_transfer_params"]["remote_block_ids"] == [1]
        result = dict(
            choices=[dict(token_ids=[43, 53])], usage=dict(prompt_tokens=3, completion_tokens=2)
        )
        return httpx.Response(200, text="data: " + json.dumps(result) + "\n\ndata: [DONE]\n\n")

    async def test():
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            return await split.request(
                client,
                ["http://producer", "http://decoder"],
                "split",
                1,
                dict(kind="stream", prompt=[10, 20], output=3),
                lambda _: None,
            )

    row = asyncio.run(test())
    assert calls[0][0] == calls[1][0]
    assert [e["ids"] for e in row["events"]] == [[72], [43, 53]]
    with pytest.raises(ValueError, match="lease"):
        split.remote_request([10, 20], 3, dict(kv_transfer_params={"do_remote_prefill": True}))


def test_split_pairs(split):
    from split_cases import seeds

    for rep in range(3):
        cold = list(split.cases("mixed", rep))
        warm = list(split.cases("seeded", rep))
        assert cold == warm and len(cold) == 16
        assert len({r["sha"] for r in cold}) == 16
        assert len(seeds("seeded", warm)) == 4
        assert [r["at"] for r in cold] == sorted(r["at"] for r in cold)
        assert list(split.cases("burst", rep)) == list(split.cases("primed", rep))
        assert [c["label"] for c in split.cases("quality", rep)] == list("BADC" * 9)


def test_split_barrier_and_window(split):
    records = [
        dict(r, seq=i, start_s=0, latency_ms=300, events=[dict(ids=[n], ms=n) for n in range(256)])
        for i, r in enumerate(split.cases("quiet", 0))
    ]
    split.check_rows("quiet", 0, records, 0.024)
    for at in (0.022, 0.256):
        with pytest.raises(ValueError, match="release"):
            split.check_rows("quiet", 0, records, at)
    records[1]["seq"] = 0
    with pytest.raises(ValueError, match="Offer"):
        split.check_rows("quiet", 0, records, 0.024)
    records[1]["seq"] = 1
    records[0]["events"].pop()
    with pytest.raises(ValueError, match="stream"):
        split.check_rows("quiet", 0, records, 0.024)


def test_split_archive(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import run_pair

    path = tmp_path / "src.tgz"
    digest = run_pair.archive(path)
    with tarfile.open(path) as f:
        assert not any(".lab" in k for k in f.getnames())
        f.extractall(tmp_path, filter="data")
    subprocess.run(["bash", "-n", "scripts/phase14-trial.sh"], cwd=tmp_path, check=True)
    subprocess.run(["bash", "-n", "scripts/lab"], check=True)
    commands = run_pair.commands(
        "test",
        {k: dict(address=k) for k in run_pair.ROLES},
        "source",
        digest,
        "prefix",
        ["split-0"],
        300,
    )
    subprocess.run(["sh", "-n"], input="\n".join(commands), text=True, check=True)
    subprocess.run(
        [sys.executable, "-c", "import sys;sys.path.insert(0,'benchmarks');import split_trial"],
        cwd=tmp_path,
        check=True,
    )


def test_split_counters_require_transport(split):
    from split_report import counters

    success = "vllm:request_success_total 1\n"
    sources = """vllm:prompt_tokens_by_source_total{source="local_compute"} 0
vllm:prompt_tokens_by_source_total{source="local_cache_hit"} 0
vllm:prompt_tokens_by_source_total{source="external_kv_transfer"} 0
"""
    metrics = (
        success
        + sources.replace('local_compute"} 0', 'local_compute"} 1').replace(
            'external_kv_transfer"} 0', 'external_kv_transfer"} 512'
        )
        + """vllm:nixl_bytes_transferred_count 1
vllm:nixl_bytes_transferred_sum 75497472
vllm:nixl_xfer_time_seconds_sum 0.12
vllm:external_prefix_cache_hits_total 512
vllm:request_prefill_kv_computed_tokens_sum 513
"""
    )
    group = dict(
        arm="split",
        rows=[dict(lane=1, usage=dict(prompt_tokens=513))],
        samples=[],
        before=["", sources],
        after=[success, metrics],
    )
    assert counters(group)["transfer_mib"] == 72
    assert counters(group)["mean_xfer_ms"] == 120
    assert counters(group)["decoder_computed"] == 1
    with pytest.raises(ValueError, match="Missing prompt source"):
        counters(dict(group, after=[success, success]))
    for invalid in [
        success + sources,
        metrics + "vllm:nixl_num_failed_transfers_total 1\n",
        metrics.replace('local_compute"} 1', 'local_compute"} 513'),
        metrics.replace('external_kv_transfer"} 512', 'external_kv_transfer"} 511'),
    ]:
        with pytest.raises(ValueError, match="handoff"):
            counters(dict(group, after=[success, invalid]))


def test_split_integrity(split, tmp_path):
    from hashlib import sha256

    from split_report import manifest

    (tmp_path / "trace").write_bytes(b"good")
    check = sha256(b"good").hexdigest() + "  ./trace\n"
    table = tmp_path / "SHA256SUMS"
    table.write_text(check)
    assert manifest(tmp_path) == 1
    for line in [check * 2, check.replace("./", "../"), ""]:
        table.write_text(line)
        with pytest.raises(ValueError):
            manifest(tmp_path)
    table.write_text(check)
    (tmp_path / "trace").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="Checksum"):
        manifest(tmp_path)


def test_split_no_double_first_and_deadlines(split):
    from split_report import delivery, offer

    r = dict(
        kind="chat",
        seq=0,
        start_s=0.1,
        at=0,
        sha="xx",
        size=512,
        lane=1,
        latency_ms=31000,
        events=[dict(ids=[1], ms=11950), dict(ids=[2], ms=16000)],
    )
    miss = offer(r, "mixed", 0)
    win = offer(dict(r, start_s=0), "mixed", 0)
    assert miss["first_ms"] == 12050 and miss["second_gap_ms"] == 4050 and not miss["won"]
    assert miss["second_ms"] == 16100 and miss["completion_on_time"]
    assert win["won"] and delivery([win, miss], 40)["useful_tps"] == 0.05
    p = dict(
        choices=[dict(token_ids=[999])],
        usage=dict(prompt_tokens=2),
        kv_transfer_params=dict(do_remote_prefill=True, remote_engine_id="e", remote_block_ids=[6]),
    )
    assert split.remote_request([10, 20], 4, p, verify=True)["prompt"] == [10, 20]


def test_split_accounting_and_handoff(split):
    from split_report import check_protocol

    request = dict(
        lane=1,
        kind="stream",
        seq=0,
        size=112,
        output=256,
        first=7,
        producer_ms=120,
        events=[dict(ms=121, ids=[7])],
        usage=dict(prompt_tokens=113, completion_tokens=255),
    )
    check_protocol("split", request)
    for change in [
        dict(lane=0),
        dict(first=8),
        dict(producer_ms=130),
        dict(usage=dict(prompt_tokens=112, completion_tokens=256)),
    ]:
        with pytest.raises(ValueError):
            check_protocol("split", request | change)


def test_split_criteria_do_not_reward_lower_goodput(split):
    from split_report import acceptance

    runs, offers, windows = [], [], {}
    for arm, p95, wins, rate in (
        ("balanced", 320, 10, 70),
        ("tuned", 400, 11, 60),
        ("split", 150, 9, 50),
        ("fp8", 170, 11, 59),
    ):
        for _rep in range(3):
            runs.extend(
                [
                    dict(
                        arm=arm,
                        group="burst",
                        p95_ms=p95,
                        p95_first_ms=5,
                        p95_second_gap_ms=8,
                        p95_elapsed_ms=10,
                    ),
                    dict(arm=arm, group="mixed", wins=wins, offered=16, useful_tps=rate),
                    dict(arm=arm, group="quality", correct=36, offered=36),
                ]
            )
            offers.append(dict(arm=arm, group="burst", kind="arrival", first_ms=5))
        windows[arm, "burst"] = [p95] * 3
    result = {r["arm"]: r for r in acceptance(runs, offers, windows)}
    assert result["tuned"]["role"] == "control"
    assert result["split"]["passed"] == 0 and result["fp8"]["passed"] == 1
