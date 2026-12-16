"""Local controls for the Phase 15 lab client. No credentials or model weights."""

import asyncio
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def routes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import route_cases

    return route_cases


def test_iteration_order_and_terminal_visibility(routes):
    from route_report import schedule_audit

    requests = [1056, 2080, 32]
    steps = [(i, 1, n, 0, 0) for i, n in enumerate((1056, 2048, 32, 32))]
    complete = schedule_audit(steps, requests)
    assert complete["expected_tokens"] == complete["logged_tokens"] == sum(requests)
    assert schedule_audit(steps[:-1], requests)["unlogged_final_tokens"] == 32
    for bad in (steps[:-2], steps[1:], steps + steps[-1:], steps[::-1]):
        with pytest.raises(ValueError, match="schedule"):
            schedule_audit(bad, requests)
    with pytest.raises(ValueError, match="schedule"):
        schedule_audit(steps, requests + [1056])


def test_remaining_work_crossover_and_admission(routes):
    costs = [{(1024, True): 45, (1024, False): 165}] * 2
    item = routes.Offer(0, 100, "load1", 1, 7)
    caches = [routes.Residency(1024, []), routes.Residency(1024, [(7, 1024)])]
    estimate = routes.predict(item, 100, [[], [(1, 165, 0)]], caches, costs)
    assert estimate[1]["wait"] == 65
    assert routes.select(item, "fewest", estimate, 100) == 0
    assert routes.select(item, "remaining", estimate, 100) == 1
    busy = routes.predict(item, 100, [[], [(1, 165, 0), (2, 100, None)]], caches, costs)
    assert routes.select(item, "remaining", busy, 100) == 0
    assert routes.select(item, "guard", busy, 100) == 0
    full = routes.predict(item, 100, [[(0, 120, 0)], [(1, 160, 90)]], caches, costs)
    assert routes.select(item, "guard", full, 100) is None
    assert routes.placement(routes.Offer(0, 100, "trigger", 0, 7), "guard", "cold", full, 100) == 1
    assert routes.choose_probe(1, 1024, 60, 1024, costs)["remaining"] == 1
    assert routes.choose_probe(1, 1024, 10, 1024, costs)["remaining"] == 0


def test_order_and_capacity_controls(routes):
    for rep in range(3):
        for order in routes.ORDERS:
            items = routes.trace(rep, order)
            assert len(items) == 257 and items == routes.trace(rep, order)
            assert [x.seq for x in items] == list(range(len(items)))
            assert all(a.at <= b.at for a, b in zip(items, items[1:], strict=False))
            for phase in {i.phase for i in items} - {"trigger"}:
                assert len({i.key for i in items if i.phase == phase}) == 32
            keys = routes.seeds(rep, order)[1]
            tight = routes.Residency(16 * 1024, keys)
            spare = routes.Residency(17 * 1024, keys)
            for c in (tight, spare):
                c.touch(keys[0][0], 1024)
                c.touch(1, 1024)
            assert keys[1][0] not in tight.entries and keys[1][0] in spare.entries


def test_one_miss_is_distinct_from_persistent_queueing(routes):
    from route_pilot import simulate, sweep_stats

    times = {False: 165, True: 46}

    def run(slots, shock, policy="home"):
        return list(sweep_stats(simulate(0, "cycle", slots, policy, shock, times)))

    home = run(16, "cold")
    assert home[1]["misses"] == 16 and home[2]["misses"] == 0 and home[2]["wins"] < 32
    assert all(r["misses"] == 0 for r in run(16, "delay") + run(17, "cold"))
    loop = run(16, "cold", "remaining")
    assert loop[3]["misses"] and loop[4]["misses"]
    guarded = run(16, "cold", "guard")
    assert guarded[1]["rejected"] and guarded[1]["wins"] < guarded[1]["offered"]


def test_feedback_requires_both_windows_and_headroom(routes):
    from route_report import feedback

    groups, sweeps = [], []
    for order in routes.ORDERS:
        for p in routes.PRESSURE:
            for rep in range(3):
                key = dict(policy=p, order=order, repeat=rep)
                groups.append(dict(**key, arm="tight", shock="cold", evictions=2))
                for arm in ("tight", "spare"):
                    for shock in routes.SHOCKS:
                        for phase in ("load3", "load4"):
                            bad = shock == "cold" and arm == "tight"
                            sweeps.append(
                                dict(
                                    **key,
                                    arm=arm,
                                    shock=shock,
                                    phase=phase,
                                    offered=32,
                                    wins=8 if bad else 32,
                                    misses=8 if bad else 0,
                                    partial=0,
                                    computed=9216 if bad else 1024,
                                )
                            )
    assert all(r["sustained"] for r in feedback(sweeps, groups))
    for row in sweeps:
        if row["phase"] == "load4" and row["shock"] == "cold":
            row["computed"] = 9216
    assert not any(r["sustained"] for r in feedback(sweeps, groups))


def test_routing_archive_and_client_import(tmp_path, monkeypatch, routes):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import run_pair

    archive = tmp_path / "source.tar.gz"
    run_pair.archive(archive, routing=True)
    with tarfile.open(archive) as f:
        assert "plans/phase15-routing.md" in f.getnames()
        assert not any(".lab" in n for n in f.getnames())
        f.extractall(tmp_path, filter="data")
    subprocess.run(["bash", "-n", "scripts/phase14-trial.sh"], cwd=tmp_path, check=True)
    subprocess.run(
        [sys.executable, "-c", "import sys;sys.path.insert(0,'benchmarks');import route_trial"],
        cwd=tmp_path,
        check=True,
    )


def test_route_protocol_rejects_partial_response(routes, tmp_path):
    import route_trial

    class Tokenizer:
        def decode(self, ids):
            return "B"

    async def go():
        def serve(req):
            return httpx.Response(
                200,
                json=dict(
                    choices=[dict(token_ids=[1])],
                    usage=dict(
                        prompt_tokens=1056,
                        completion_tokens=1,
                        prompt_tokens_details=dict(cached_tokens=999),
                    ),
                ),
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            c = route_trial.Client(client, ["http://worker"], tmp_path, Tokenizer())
            with pytest.raises(ValueError, match="hit"):
                await c.request(0, ({"prompt": [99] * 1056}, "B", "sha"))

    asyncio.run(go())


def test_client_archive_and_counter_reconciliation(routes, tmp_path, monkeypatch):
    import route_report
    import route_trial

    class Lab(route_trial.Client):
        def prompt(self, n, key, turn):
            return (n, key, turn), "A", f"input-{key}-{turn}"

        async def reset(self):
            self.seen = [routes.Residency(16384, []) for _ in range(2)]
            self.history = [[], []]

        async def request(self, h, item):
            (n, key, _), label, sha = item
            start = route_trial.now()
            hit = n if key in self.seen[h].entries else 0
            self.seen[h].touch(key, n)
            self.history[h].append(hit)
            usage = dict(
                completion_tokens=1,
                prompt_tokens=n + 32,
                prompt_tokens_details={"cached_tokens": hit},
            )
            return dict(
                sha=sha,
                label=label,
                answer=label,
                correct=1,
                lane=h,
                hit=hit,
                usage=usage,
                output=1,
                service=route_trial.now() - start,
                ttft_ms=route_trial.now() - start,
            )

        async def metrics(self):
            def counts(history):
                n, hits = len(history), sum(history)
                retired = max(0, (n - 16) * 16 - hits // 64)
                return f"""vllm:request_success_total {n}
vllm:prefix_cache_hits_total {hits}
vllm:request_prefill_kv_computed_tokens_sum {n * 1056 - hits}
vllm:num_preemptions_total 0
vllm:kv_block_lifetime_seconds_count {n + retired}
"""

            return [counts(h) for h in self.history]

    # A virtual clock moves to the next release without sleeping through a ramp.
    offset = 0
    real = route_trial.now

    async def advance(at):
        nonlocal offset
        offset = max(offset, at - real())
        await asyncio.sleep(0)

    monkeypatch.setattr(route_trial, "now", lambda: real() + offset)
    monkeypatch.setattr(route_trial, "wait", advance)
    lab = Lab(None, [], tmp_path, None)
    costs = [{(1024, True): 46, (1024, False): 166}] * 2
    asyncio.run(lab.replay(0, 16, "cycle", "home", "cold", costs))
    data = route_report.read(tmp_path / "cycle-home-cold.json.gz")
    assert route_report.audit(data, {}) == 17 * 16
    data["rows"][10]["seq"] = 9
    with pytest.raises(ValueError, match="duplicate"):
        route_report.audit(data, {})
    data["rows"][10]["seq"] = 10
    data["stats"][1]["preemptions"] = 1
    with pytest.raises(ValueError, match="Counter mismatch"):
        route_report.audit(data, {})
