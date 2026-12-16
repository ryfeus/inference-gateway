import asyncio
import json
import tarfile
from collections import Counter
from dataclasses import replace
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import tier_trial

    return tier_trial


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_paired_inputs_and_matrix(trial, monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    from run_pair import TIERS, archive
    from tier_cases import MIXES, MODES, budgets, groups, offers

    assert TIERS == MODES
    counts = Counter()
    for rep in range(3):
        for mode in MODES:
            for policy, mix in groups(mode, rep):
                counts[rep, policy, mix, budgets(mode)] += 1
        for mix, n in zip(MIXES, (16, 32, 34), strict=True):
            jobs = offers(mix, rep)
            assert len(jobs) == n
            assert [o.seq for o in jobs] == list(range(n))
            assert sorted(o.at for o in jobs) == [o.at for o in jobs]
            assert all(o.size + o.output <= 8448 for o in jobs)
            assert len({o.payload("priority")["sha"] for o in jobs}) == n
            assert sum(o.wave == "ongoing" for o in jobs) == 4
            assert jobs[4].at == 1500
            if mix == "reversal":
                assert jobs[16].at == 24000
    assert len(counts) == 72 and set(counts.values()) == {1}
    path = tmp_path / "archive.tgz"
    archive(path, tiers=True)
    with tarfile.open(path) as tf:
        for name in ("tier_cases", "tier_trial", "split_trial", "scheduling"):
            assert tf.getmember(f"benchmarks/{name}.py").isfile()
        assert tf.getmember("plans/phase20-tier-budgets.md").isfile()


def test_borrowing_and_duplicate_protection(trial):
    from tier_cases import Router, offers

    jobs = offers("batch", 0)
    r = Router("adaptive")
    assert [r.issue(o) for o in jobs[:11]] == [0] * 4 + [1] * 7
    assert r.issue(jobs[11]) == 0
    assert r.load == [5, 7]
    r.finish(0)
    with pytest.raises(ValueError, match="duplicate"):
        r.finish(0)
    assert r.issue(jobs[12]) == 0
    with pytest.raises(ValueError, match="duplicate"):
        r.issue(jobs[12])
    assert [r.issue(o) for o in jobs[13:16]] == [1, 0, 1]
    assert r.load == [6, 9]
    assert r.issue(jobs[16]) == 1
    for i in list(r.pending):
        r.finish(i)
    assert r.load == [0, 0]
    assert [r.issue(replace(o, seq=r.cursor, kind="routing")) for o in jobs[:8]] == [
        0,
        0,
        0,
        0,
        1,
        1,
        0,
        1,
    ]


URLS = ("http://first.invalid", "http://second.invalid")


def completed(n, size, *, done=True):
    event = 'data: {"choices":[{"token_ids":[73]}]}\n\n'
    usage = {
        "prompt_tokens": size,
        "completion_tokens": n,
        "prompt_tokens_details": {"cached_tokens": 0},
    }
    body = event * n + "data: " + json.dumps({"usage": usage}) + "\n\n"
    return httpx.Response(200, text=body + ("data: [DONE]\n\n" if done else ""))


@pytest.mark.anyio
@pytest.mark.parametrize("policy", ["shared", "priority", "adaptive", "dedicated"])
async def test_concurrent_placement_and_streams(trial, policy):
    from tier_cases import offers

    jobs = offers("balanced", 0)
    sent = []

    async def handler(req):
        p = json.loads(req.content)
        sent.append((req.url.host, p["priority"]))
        await asyncio.sleep(0)
        return completed(p["max_tokens"], len(p["prompt"]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data = await trial.replay(client, URLS, jobs, policy, scale=0)
    assert len(sent) == len(data["rows"]) == len(jobs)
    assert len(data["events"]) == 2 * len(jobs)
    assert sorted(seq for e, seq, _ in data["events"] if e == "end") == list(range(len(jobs)))
    for o, r in zip(jobs, data["rows"], strict=True):
        assert r["sha"] == o.payload("shared")["sha"]
        assert len(r["events"]) == o.output
        if policy in ("shared", "priority"):
            assert r["lane"] == o.seq % 2
        elif policy == "dedicated":
            assert r["lane"] == o.home
    assert {p for h, p in sent} == ({-10, 0, 10, 20} if policy == "priority" else {0})


@pytest.mark.anyio
@pytest.mark.parametrize("broken", ["status", "framing", "usage"])
async def test_stream_failure_cancels_sibling_without_retry(trial, broken):
    from tier_cases import offers

    ready = asyncio.Event()
    cancelled = asyncio.Event()
    calls = []

    async def handler(req):
        calls.append(req.url.host)
        if req.url.host == "first.invalid":
            ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        await ready.wait()
        if broken == "status":
            return httpx.Response(503)
        return completed(384, 512 + int(broken == "usage"), done=broken != "framing")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ExceptionGroup) as errors:
            await trial.replay(client, URLS, offers("balanced", 1)[:2], "shared")
    assert isinstance(errors.value.exceptions[0], ValueError)
    assert cancelled.is_set() and calls == ["first.invalid", "second.invalid"]


def test_joint_rule_preserves_both_latency_classes(trial):
    from tier_report import verdict

    base = dict(stall95_ms=400, batch_wins=3, batch_rate=0.2, routing=1, interactive=7)
    gain = dict(base, stall95_ms=150, batch_wins=4, batch_rate=0.22)
    assert verdict(base, gain)
    for key in ("stall95_ms", "batch_wins", "batch_rate"):
        assert not verdict(base, {**gain, key: base[key]})
    for key in ("routing", "interactive"):
        assert not verdict(base, {**gain, key: base[key] - 1})


def test_overlapping_work_and_gap_boundaries(trial):
    from tier_report import busy_ms, window

    assert (
        busy_ms(
            [
                dict(start_ms=a, finish_ms=b)
                for a, b in [(100, 600), (0, 300), (150, 180), (700, 900)]
            ]
        )
        == 800
    )
    incumbents = [
        dict(wave="ongoing", times=[1100, 1400, 1510, 1950, 2100, 2170]) for _ in range(4)
    ]
    rows = [
        *incumbents,
        dict(wave="first", times=[1850]),
        dict(wave="batch", times=[2010]),
        dict(wave="second", times=[25000]),
    ]
    s = window(rows)
    assert (s["gaps"], s["stall95_ms"], s["window_ms"]) == (12, 440, 510)
    assert s["incumbents_at_end"] == 4
    assert (s["over_100_ms"], s["over_200_ms"], s["over_800_ms"]) == (12, 4, 0)


def test_scheduler_charges_all_scored_positions(trial):
    from tier_report import schedule

    work = [dict(computed=512, output=6, completed=2)]
    steps = [
        (0, 1, 128, 0, 0),
        (1, 0, 0, 1, 3),
        (2, 2, 512, 0, 0),
        (3, 0, 0, 2, 4),
        (4, 1, 128, 0, 0),
        (5, 0, 0, 1, 1),
    ]
    s = schedule(steps, work, 512)
    assert s["final_probe_missing"] == 2
    assert work[0]["max_tokens"] == 512 and work[0]["iterations"] == 2
    with pytest.raises(ValueError):
        schedule(steps[:3] + steps[4:], work, 512)
    with pytest.raises(ValueError):
        schedule(steps, work, 256)
    with pytest.raises(ValueError):
        schedule(steps, [dict(work[0], computed=400)], 512)


@pytest.mark.anyio
async def test_audit_replays_placements_and_uses_scheduled_deadline(trial):
    from tier_cases import offers
    from tier_report import dispatch

    jobs = offers("balanced", 0)

    def handler(req):
        p = json.loads(req.content)
        return completed(p["max_tokens"], len(p["prompt"]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        d = await trial.replay(client, URLS, jobs, "shared", scale=0)
    d.update(policy="shared", mix="balanced")
    # Synthesize a deterministic timeline, including two different queue delays.
    events = []
    for o, r in zip(jobs, d["rows"], strict=True):
        first = 5001 if o.kind == "routing" else 100
        r["start_ms"] = o.at + 20
        for i, e in enumerate(r["events"]):
            e["ms"] = first - 20 + i * 30
        r["latency_ms"] = r["events"][-1]["ms"] + 1
        events.extend([("offer", o.seq, o.at), ("end", o.seq, r["start_ms"] + r["latency_ms"] + 1)])
    d["events"] = sorted(events, key=lambda e: e[2])
    d["seconds"] = d["events"][-1][2] / 1000
    scored = list(dispatch(d, 0))
    assert len(scored) == 16
    assert all(r["won"] == int(r["kind"] != "routing") for r in scored)
    assert scored[0]["second_ms"] == 130 and scored[0]["first_gap_ms"] == 30
    d["rows"][1]["lane"] = 0
    with pytest.raises(ValueError, match="misrouted"):
        list(dispatch(d, 0))
    d["rows"][1]["lane"] = 1
    d["rows"][1]["events"].pop()
    with pytest.raises(ValueError, match="Broken"):
        list(dispatch(d, 0))
