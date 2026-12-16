import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import batching_trial

    return batching_trial


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_registered_workloads(trial):
    from batching_evidence import group_name, matrix

    plan = dict(matrix())
    assert len(plan) == 16 and sum(map(len, plan.values())) == 414
    for specs in plan.values():
        assert len(specs) == len(set(map(group_name, specs)))
    for rep in range(3):
        assert len(set(trial.routes(rep))) == 24
        intact, loss = trial.scenarios(rep, True)
        assert intact.offers() == loss.offers() and len(loss.offers()) == 17
        for c in trial.scenarios(rep, False):
            assert c.offers() == replace(c, policy="wait").offers()
            assert sum(n for _, n in c.prime(1)) == 16384
            assert len({o.seq for o in c.offers()}) == len(c.offers())
            assert [o.deadlines for o in c.offers() if o.safe] == [(5050, 10050)]
            extra = [o for o in c.offers() if o.role == "sustained"]
            if c.mode == "sustained":
                assert [o.at for o in extra] == [200 + 125 * i for i in range(32)]
                assert c.prefix == 8192 and c.busy == 4 and c.fault in ("429", "503")
            else:
                assert not extra


@pytest.mark.anyio
async def test_out_of_order_and_matched_gate(trial):
    lane = trial.Lane()
    entry, release = asyncio.Event(), asyncio.Event()

    async def slow():
        entry.set()
        await release.wait()
        return {}

    async def fast():
        return {}

    epoch = trial.now()
    lane.admit(0, 500, False)
    a = asyncio.create_task(lane.run(0, epoch, slow))
    await entry.wait()
    with pytest.raises(ValueError, match="Duplicate"):
        lane.admit(0, 1, False)
    with pytest.raises(ValueError, match="Duplicate"):
        await lane.run(0, epoch, fast)
    lane.admit(1, 50, False)
    await asyncio.wait_for(lane.run(1, epoch, fast), 1)
    assert list(lane.pending) == [0]
    release.set()
    await a
    lane.admit(2, 50, True)
    lane.admit(3, 50, False)
    blocked = asyncio.create_task(lane.run(3, epoch, fast))
    await asyncio.sleep(0)
    assert not blocked.done()
    pause = await lane.run(2, epoch, None, 5)
    assert (await blocked)["start"] >= pause["finish"] and not lane.pending


def test_scheduler_clock_work_and_duplicates(tmp_path, trial):
    import batching_evidence as ev
    import batching_observer

    class Scheduler:
        def add_request(self, request):
            pass

        def schedule(self):
            return SimpleNamespace(num_scheduled_tokens={"a": 16, "b": 32})

        def reset_prefix_cache(self):
            return True

    batching_observer.install(Scheduler, tmp_path)
    scheduler = Scheduler()
    for key, n in (("a", 16), ("b", 32)):
        r = SimpleNamespace(request_id=key, prompt_token_ids=[n])
        scheduler.add_request(r)
        with pytest.raises(ValueError, match="Duplicate"):
            scheduler.add_request(r)
    with pytest.raises(ValueError, match="Undrained"):
        scheduler.reset_prefix_cache()
    scheduler.schedule()
    scheduler.schedule()
    scheduler.reset_prefix_cache()
    first, second, end = ev.lines(tmp_path / "queue.jsonl")
    assert first["tokens"] == 48 and second["first"] == [] and end == {"reset": True}
    jobs = [dict(sha=trial.digest([n]), submitted=0) for n in (32, 16)]
    assert ev.observe([first, second], [], jobs) == 2
    assert jobs[1]["queue"] >= jobs[0]["queue"] >= 0
    with pytest.raises(ValueError, match="Missing"):
        ev.observe([first], [], jobs + [jobs[0]])
    with pytest.raises(ValueError, match="Unmatched"):
        ev.observe([first], [], jobs[:1])
    with pytest.raises(ValueError, match="Invalid"):
        ev.observe([dict(first, tokens=2049)], [], jobs)


URLS = ("http://primary.invalid", "http://peer.invalid")


@pytest.mark.anyio
@pytest.mark.parametrize("error", ["transport", "silent", "complete"])
async def test_primary_loss_is_never_replayed(tmp_path, trial, error):
    from batching_evidence import interruption

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"token_ids":[11]}]}\n\n'
            assert (tmp_path / "first-token").exists()
            if error == "transport":
                raise httpx.ReadError("lost")
            if error == "complete":
                yield b'data: {"usage":{"completion_tokens":1}}\n\ndata: [DONE]\n\n'

    calls = []

    def handler(req):
        calls.append(req.url.host)
        return httpx.Response(200, stream=Stream())

    case = list(trial.scenarios(0, True))[1]
    offer = replace(case.offers()[0], at=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        d = trial.BatchedDriver(case, client, URLS, tmp_path)
        row = await d.run(offer, {})
        with pytest.raises(ValueError, match="Duplicate"):
            await d.run(offer, {})
    row["error"] = d.errors.get(offer.seq)
    result = interruption(case, [row])
    assert calls == ["primary.invalid"] and not any(d.pending)
    assert result["clean_error"] == int(error == "transport")
    assert result["terminal"] == int(error == "complete")
    if error == "silent":
        assert result["error"] == "silent_eof"
    row["finish"] = 10001
    assert not interruption(case, [row])["clean_error"]


@pytest.mark.anyio
async def test_cancellation_while_five_in_flight(tmp_path, trial):
    full = asyncio.Event()
    seen = []

    async def handler(req):
        seen.append(req.url.host)
        if len(seen) == 5:
            full.set()
        if req.url.host == "peer.invalid":
            return httpx.Response(503)
        await asyncio.Future()

    case = trial.Scenario(0, 8192, 5, 0, "saturation", "warm")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        d = trial.BatchedDriver(case, client, URLS, tmp_path)
        tasks = [asyncio.create_task(d.run(o, {})) for o in case.offers()[:5]]
        try:
            await asyncio.wait_for(full.wait(), 1)
            row = await d.run(case.offers()[5], {})
            proof, remote = row["attempts"]
            assert proof["depth"] == 5 and proof["submitted"] is None
            assert remote["status"] == 503 and remote["submitted"] is not None
            assert seen == ["primary.invalid"] * 5 + ["peer.invalid"]
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert not any(d.pending)


def test_batched_residency_decision(trial):
    from batching_report import first_returns

    rows = [
        dict(
            workload="synthetic",
            name="high",
            arm="hold",
            hit=2048,
            length=2048,
            evictions=1,
            seed=i // 3,
            peak_width=2,
            queue_ms=1,
            won=0,
            ttft_ms=5001,
        )
        for i in range(9)
    ]
    assert first_returns(rows, "hold")["status"] == "confirmed"
    rows[0]["ttft_ms"] = 5000
    assert first_returns(rows, "hold")["status"] == "weakened"
    for r in rows[1:5]:
        r["ttft_ms"] = 4999
    result = first_returns(rows, "hold")
    assert result["status"] == "reversed" and result["wins"] == 0
    rows[1]["peak_width"] = 1
    assert first_returns(rows, "hold")["status"] == "untested"
    rows[1].update(peak_width=2, hit=0)
    assert first_returns(rows, "hold")["status"] == "untested"


def test_reject_serial_or_incomplete_evidence(tmp_path, trial):
    import batching_evidence as ev

    with pytest.raises(ValueError, match="Incomplete"):
        ev.restore([])
    (tmp_path / "queue.jsonl").write_text(json.dumps({"reset": True}) + "\n")
    with pytest.raises(ValueError, match="reset count"):
        ev.journal(tmp_path, "tight", 24)
    config = dict(
        model_config=dict(dtype="torch.bfloat16", enforce_eager=True, max_model_len=16640),
        cache_config=dict(
            cache_dtype="auto",
            block_size=64,
            enable_prefix_caching=True,
            kv_cache_memory_bytes=ev.KV_BYTES,
            num_gpu_blocks=513,
        ),
        scheduler_config=dict(
            max_num_seqs=8, max_num_batched_tokens=2048, enable_chunked_prefill=True
        ),
    )
    (tmp_path / "engine.log").write_text("observed")
    for width in (8, 1):
        config["scheduler_config"]["max_num_seqs"] = width
        (tmp_path / "config.json").write_text(json.dumps({"vllm_config": config}))
        if width == 8:
            ev.check_engine(tmp_path, "hold")
        else:
            with pytest.raises(ValueError, match="Invalid engine"):
                ev.check_engine(tmp_path, "hold")


def test_pair_price_requires_unmodified_plan(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import phase23_plan as plan

    changes = []
    for (kind, name), count in plan.EXPECTED.items():
        for _ in range(count):
            after = {}
            if kind == "aws_instance":
                after = dict(
                    subnet_id="shared",
                    instance_type="g6.2xlarge",
                    associate_public_ip_address=True,
                    root_block_device=[
                        dict(
                            volume_size=220,
                            volume_type="gp3",
                            encrypted=True,
                            delete_on_termination=True,
                        )
                    ],
                )
            changes.append(
                dict(
                    type=kind,
                    name=name,
                    mode="managed",
                    change=dict(actions=["create"], after=after),
                )
            )
    example = dict(variables=dict(region=dict(value="us-west-2")), resource_changes=changes)
    assert "$8.06" in plan.estimate(example)
    for index, change in enumerate(changes[2:5]):
        change["index"] = ("peer", "trial", 0)[index]
        stamp = dict(rfc3339="2026-12-14T20:00:00Z")
        change["change"] = dict(actions=["no-op"], before=stamp, after=stamp.copy())
    assert "3 retained" in plan.estimate(example)
    changes[2]["change"]["after"]["rfc3339"] = "2026-12-14T20:10:00Z"
    with pytest.raises(ValueError, match="partial"):
        plan.estimate(example)
    changes[2]["change"]["after"] = stamp
    changes[0]["change"]["actions"] = ["no-op"]
    with pytest.raises(ValueError, match="partial"):
        plan.estimate(example)
    changes[0]["change"]["actions"] = ["create"]
    changes[0]["change"]["after"]["subnet_id"] = "different"
    with pytest.raises(ValueError, match="subnet"):
        plan.estimate(example)
    changes[0]["change"]["actions"] = ["delete", "create"]
    with pytest.raises(ValueError, match="unexpected"):
        plan.estimate(example)


def test_all_paired_decisions_with_control_only_inputs(trial):
    """Synthetic ties test the complete reporting matrix without fabricating engine evidence."""
    from collections import defaultdict

    import batching_report as report
    from failover_report import paired
    from route_cases import trace
    from route_report import feedback

    t = defaultdict(list)
    for arm in trial.SINGLE:
        groups = []
        for rep in range(3):
            for n in (2048, 4096, 8192):
                t["residency"].append(
                    dict(
                        workload="synthetic",
                        arm=arm,
                        name="high",
                        length=n,
                        seed=1701 + rep,
                        hit=n,
                        evictions=1,
                        ttft_ms=6100,
                        won=0,
                        peak_width=2,
                        queue_ms=5000,
                    )
                )
            for workload in ("public", "synthetic"):
                groups.append(
                    (
                        workload,
                        arm,
                        1701 + rep,
                        "test",
                        10,
                        [(1, "hot", 0, 4, 6100, []), (2, "other", 1, 4, 5, [])],
                    )
                )
        t["costs"].extend(report.group_costs("23A", groups))
    for rep in range(3):
        for pool in ("tight", "spare"):
            for order, policy, shock in trial.routes(rep):
                key = dict(arm=pool, order=order, repeat=rep, policy=policy, shock=shock)
                t["routing"].append(dict(key, wins=256, rate=1, evictions=0, peak_width=2))
                for phase in {o.phase for o in trace(rep, order)} - {"trigger"}:
                    t["sweeps"].append(
                        dict(
                            key,
                            phase=phase,
                            wins=32,
                            offered=32,
                            computed=1024,
                            misses=0,
                            partial=0,
                        )
                    )
        for case in trial.scenarios(rep, False):
            items = [
                dict(
                    role=o.role,
                    won=int(o.role != "target"),
                    finish=o.at + 12,
                    at=o.at,
                    attempts=1,
                    ttft=5,
                    hit=0,
                    remaining_ms=999,
                )
                for o in case.offers()
            ]
            t["failover"].append(report.summarize_c(case, items, 10, [dict(peak_width=2)] * 2))
        for case in trial.scenarios(rep, True):
            t["loss"].append(dict(mode=case.mode, clean_error=0, tokens=1, wins=16))
    t["feedback"] = list(feedback(t["sweeps"], t["routing"]))
    for mode in ("base", "sustained"):
        t["comparisons"].extend(
            dict(mode=mode, **r) for r in paired(report.matching(t["failover"], mode=mode))
        )
    a, b, c, loss = report.claims(t)
    assert "confirmed" in a and "weakened" in b and "weakened" in c
    assert "0/3 clean errors" in loss
    assert len(t["protection"]) == 4 and not any(r["delivery_win"] for r in t["protection"])


def test_pooled_routing_counts_rejections_and_uses_worker_queues(trial):
    from batching_comparison import pool_routes

    key = ("tight", "cycle", "guard", "cold")
    completed = dict(ok=1, won=1, queue=0.8, prompt=1056, hit=1024, at=0, submitted=3)
    rejected = dict(ok=0, won=0, submitted=None)
    group = ([completed] * 255 + [rejected], 20)
    (pooled,) = pool_routes({key: [group] * 3})
    assert (pooled["offers"], pooled["wins"], pooled["rejected"]) == (768, 765, 3)
    assert pooled["queue_p95_ms"] == 0.8 and pooled["submission_p95_ms"] == 3
    assert pooled["computed"] == 765 * 32 and pooled["rate"] == 765 / 60
    with pytest.raises(ValueError, match="Missing"):
        list(pool_routes({key: [group] * 2}))


def test_published_matches_keep_fixed_denominators(trial):
    from batching_comparison import controls
    from fleet_calibration import rows

    root = Path("results/2026-12-14-l4-batching")
    tables = {key: rows(root / (key + ".csv")) for key in ("first_returns", "routing", "failover")}
    for name, fields in (
        ("first_returns", ("hits", "first_deadlines")),
        ("routing", ("wins", "offers")),
        ("failover", ("target_won", "existing_wins", "existing_offers")),
    ):
        for row in tables[name]:
            for k in fields:
                row[k] = int(row[k])
    assert [{k: str(v) for k, v in r.items()} for r in controls(tables)] == rows(
        root / "serial.csv"
    )
    for row in tables["failover"]:
        if row["busy"] == "4" and row["prefix"] == "8192":
            row["depth"] = "1"
    with pytest.raises(ValueError, match="refusal"):
        list(controls(tables))
