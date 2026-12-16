import asyncio
import threading
from pathlib import Path

import pytest


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "serving/state"))
    import registry
    import scheduler
    import server

    return registry, scheduler, server


class FakeBackend:
    def __init__(self):
        self.started = threading.Event()
        self.proceed = threading.Event()
        self.fail = False
        self.calls = 0

    def memory(self):
        return {"allocated": 0, "reserved": 0}

    def state_ids(self, text):
        return list(text)

    def state_bytes(self, length):
        return length

    def encode(self, ids, tier):
        self.calls += 1
        self.started.set()
        if not self.proceed.wait(3):
            raise RuntimeError("Test gate timed out")
        if self.fail:
            raise RuntimeError("Encode failed")
        return tuple(ids), {"bytes": len(ids)}

    def questions(self, q, length):
        return q

    def evaluate(self, jobs):
        return [{"answers": j.value} for j in jobs], {"batch_rows": [len(jobs)]}


def test_duplicate_failure_retry_and_cancelled_owner(modules):
    reg, sched, _ = modules

    async def run():
        store = reg.Registry("model:scope", 32, 3, 60)
        b = FakeBackend()
        s = sched.Scheduler(b, store, window=0)
        worker = asyncio.create_task(s.run())
        b.fail = True
        first = asyncio.create_task(s.register("one", "gpu"))
        assert await asyncio.to_thread(b.started.wait, 2)
        second = asyncio.create_task(s.register("one", "gpu"))
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        b.proceed.set()
        with pytest.raises(RuntimeError, match="Encode failed"):
            await second
        assert b.calls == 1 and not store.entries and not store.by_key
        b.fail = False
        a, c = await asyncio.gather(s.register("one", "gpu"), s.register("one", "gpu"))
        assert a["state_id"] == c["state_id"] and b.calls == 2
        assert {a["status"], c["status"]} == {"encoded", "coalesced"}
        assert (await s.register("one", "gpu"))["status"] == "hit"
        assert store.snapshot()["leases"] == 0
        s.stopping = True
        s.wake.set()
        await worker

    asyncio.run(run())


def test_retired_leases_capacity_atomicity_ttl_and_version_identity(modules):
    reg, _, _ = modules
    now = [100.0]
    store = reg.Registry("model-A:scope", 6, 3, 2, clock=lambda: now[0])

    def live(text):
        e, _ = store.reserve(text, "gpu", len(text), len(text))
        e.cache = (text,)
        store.release(e)
        return e

    a = live("aa")
    b = live("bbb")
    b.users += 1
    with pytest.raises(reg.Fault, match="pinned"):
        store.reserve("large", "gpu", 5, 5)
    assert store.get(a.handle) is a
    store.retire(b, "deletions")
    with pytest.raises(reg.Fault) as gone:
        store.get(b.handle)
    assert gone.value.status == 404 and b.cache
    store.release(b)
    assert b.cache is None
    c = live("bbb")
    assert c.handle != b.handle
    now[0] += 3
    assert store.snapshot()["entries"] == 0
    other = reg.Registry("model-B:scope", 6, 3, 2)
    assert c.key != other.reserve("bbb", "gpu", 3, 3)[0].key


def test_scheduler_deadline_fairness_and_shape_compatibility(modules):
    reg, sched, _ = modules

    async def run():
        s = sched.Scheduler(
            None, reg.Registry("x", 100, 10, 60), "cache-aware", window=0, bypass_limit=2
        )
        a = reg.Entry("a", "gpu", 20, 20)
        b = reg.Entry("b", "gpu", 20, 20)
        short = reg.Entry("s", "gpu", 6, 6)
        s.enqueue("encode", "cold")
        for i in range(3):
            s.enqueue("query", i, a, mode="single")
        urgent = s.enqueue("query", "urgent", a, priority=0, mode="single")
        expired = s.enqueue("query", "late", a, timeout=0)
        assert [j.value for j in s.select()] == ["urgent"]
        with pytest.raises(reg.Fault) as err:
            await expired
        assert err.value.status == 504
        assert [j.value for j in s.select()] == [0]
        assert [j.value for j in s.select()] == ["cold"]
        urgent.cancel()
        s.pending.clear()
        s.policy = "fifo"
        for e, mode in [(a, "mixed"), (b, "mixed"), (short, "mixed"), (a, "mixed")]:
            s.enqueue("query", None, e, mode=mode)
        assert [j.entry for j in s.select()] == [a, b]
        assert [j.entry for j in s.select()] == [short]
        s.pending.clear()
        for e in (a, b, a):
            s.enqueue("query", None, e, mode="same")
        assert len(s.select()) == 1

    asyncio.run(run())


def test_http_decision_handles_and_priorities(modules):
    from fastapi.testclient import TestClient

    reg, sched, server = modules
    b = FakeBackend()
    b.proceed.set()
    s = sched.Scheduler(b, reg.Registry("v", 100, 2, 30), window=0)
    with TestClient(server.create_app(s)) as client:
        a = client.post("/states", json={"state": "abc"}).json()
        h = a["state_id"]
        assert client.post("/states", json={"state": "abc", "tier": "cpu"}).json()["state_id"] != h
        endpoint = f"/states/{h}/decisions"
        assert client.post(endpoint, json={"questions": {"a": "x"}}).json()["answers"] == {"a": "x"}
        assert (
            client.post(endpoint, json={"questions": {"a": "x"}, "priority": 9}).status_code == 422
        )
        assert client.delete("/states/" + h).status_code == 200
        assert client.post(endpoint, json={"questions": {"a": "x"}}).status_code == 404


def test_reducer_detects_missing_questions_and_counts_shared_transfer_once(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    from state_report import answers, compare, performance

    answer = {"choice": "a", "probabilities": {"a": 0.6, "b": 0.4}}
    timing = dict(dispatch=4, batch_requests=2, queue_ms=1, transfer_bytes=12, batch_rows=[2])

    def receipt(name):
        return {"status": 200, "ms": 1.2, "result": {"answers": {name: answer}, "timing": timing}}

    group = {"seconds": 0.01, "rows": [receipt("one"), receipt("two")]}
    assert performance(group, 2)["transfer_bytes"] == 12
    assert compare(answers(group), answers(group))["exact_vector"] == 2
    with pytest.raises(ValueError, match="Different question"):
        compare(answers(group), {"one": answer})
    with pytest.raises(ValueError, match="Duplicate"):
        answers({"rows": [receipt("one"), receipt("one")]})
    with pytest.raises(ValueError, match="membership"):
        performance({"seconds": 0.01, "rows": [receipt("one")]}, 1)


def test_releasing_last_state_frees_storage_with_worker_idle(modules):
    import weakref

    reg, sched, _ = modules

    class Cache:
        pass

    class Backend(FakeBackend):
        def encode(self, ids, tier):
            cache = Cache()
            self.last = weakref.ref(cache)
            return cache, {"bytes": len(ids)}

    async def run():
        store = reg.Registry("test", 32, 2, 60)
        backend = Backend()
        s = sched.Scheduler(backend, store, window=0)
        worker = asyncio.create_task(s.run())
        r = await s.register("state", "gpu")
        assert backend.last() is not None
        store.retire(store.get(r["state_id"]), "deletions")
        await asyncio.sleep(0)
        assert backend.last() is None
        s.stopping = True
        s.wake.set()
        await worker

    asyncio.run(run())


def test_busy_worker_releases_expired_and_cancelled_jobs(modules):
    reg, sched, _ = modules

    async def run():
        b = FakeBackend()
        store = reg.Registry("local", 128, 5, 60)
        s = sched.Scheduler(b, store, window=0, max_queue=2)
        worker = asyncio.create_task(s.run())
        busy = asyncio.create_task(s.register("busy", "gpu"))
        assert await asyncio.to_thread(b.started.wait, 2)
        entry, _ = store.reserve("a", "gpu", 1, 1)
        entry.cache = True
        store.release(entry)
        first = s.enqueue("query", {}, entry, timeout=0.01)
        second = s.enqueue("query", {}, entry)
        with pytest.raises(reg.Fault, match="queue"):
            s.enqueue("query", {}, entry)
        second.cancel()
        with pytest.raises(reg.Fault, match="before dispatch"):
            await asyncio.wait_for(first, 1)
        assert not s.pending and entry.users == 0
        other = asyncio.create_task(s.register("other", "gpu"))
        await asyncio.sleep(0)
        assert store.snapshot()["gpu_reserved_bytes"] == 9
        other.cancel()
        with pytest.raises(asyncio.CancelledError):
            await other
        assert not s.pending and store.snapshot()["gpu_reserved_bytes"] == 4
        b.proceed.set()
        await busy
        s.stopping = True
        s.wake.set()
        await worker
        assert store.snapshot()["leases"] == 0 and b.calls == 1

    asyncio.run(run())


def test_active_timeout_retains_retired_generation_until_drain(modules):
    reg, sched, _ = modules

    class Blocked(FakeBackend):
        def evaluate(self, jobs):
            self.started.set()
            assert self.proceed.wait(3)
            return super().evaluate(jobs)

    async def run():
        now = [0]
        b = Blocked()
        store = reg.Registry("local", 64, 3, 1, clock=lambda: now[0])
        s = sched.Scheduler(b, store, window=0)
        old, _ = store.reserve("x", "gpu", 1, 1)
        old.cache = True
        store.release(old)
        worker = asyncio.create_task(s.run())
        request = asyncio.create_task(s.decisions(old.handle, {"q": "x"}, 0, None, "single", 0.1))
        assert await asyncio.to_thread(b.started.wait, 1)
        now[0] += 2
        store.sweep()
        assert store.get(old.handle) is old
        store.retire(old, "deletions")
        new, _ = store.reserve("x", "gpu", 1, 1)
        assert new.handle != old.handle
        with pytest.raises(reg.Fault, match="Caller timeout"):
            await request
        assert old.cache and old.users == 1
        b.proceed.set()
        s.stopping = True
        s.wake.set()
        await worker
        assert old.cache is None and s.counts["discarded"] == 1 and s.counts["wasted_ms"] > 0
        assert store.by_key[new.key] is new
        with pytest.raises(reg.Fault, match="Unknown"):
            store.get(old.handle)

    asyncio.run(run())


def test_tier_budgets_work_reserves_and_bucket_copy_bounds(modules):
    reg, sched, _ = modules

    async def run():
        store = reg.Registry("local", 8, 5, 60, cpu_limit=4)
        a, _ = store.reserve("a", "gpu", 4, 4)
        b, _ = store.reserve("b", "gpu", 4, 4)
        cpu, _ = store.reserve("c", "cpu", 4, 4)
        for e in (a, b, cpu):
            e.cache = True
            store.release(e)
        with pytest.raises(reg.Fault, match="exceeds"):
            store.reserve("d", "cpu", 5, 5)
        s = sched.Scheduler(FakeBackend(), store, max_queue=3, work_ms=150, reserve=1, copy_limit=7)
        s.enqueue("query", {}, a, mode="bucket")
        s.enqueue("query", {}, b, mode="bucket")
        with pytest.raises(reg.Fault, match="queue"):
            await s.register("new", "gpu")
        assert store.get(a.handle) is a
        s.enqueue("query", {}, cpu, priority=0)
        assert len(s.select()) == 1
        s = sched.Scheduler(None, store, work_ms=80, policy="deadline", adaptive=True)
        s.enqueue("query", {}, a, timeout=1, cost=30)
        s.enqueue("query", {}, b, timeout=0.01, cost=40)
        with pytest.raises(reg.Fault, match="work"):
            s.enqueue("query", {}, b, cost=11)
        assert s.delay() == 0 and s.select()[0].entry is b
        short = reg.Entry("short", "gpu", 2, 2)
        for bound, count in ((7, 1), (8, 2)):
            s = sched.Scheduler(None, store, copy_limit=bound)
            for e in (a, short, b):
                s.enqueue("query", {}, e, mode="bucket")
            batch = s.select()
            assert len(batch) == count and sched.copy_bytes(batch) <= bound
        s = sched.Scheduler(None, store, copy_limit=3)
        with pytest.raises(reg.Fault, match="copy"):
            s.enqueue("query", {}, cpu)

    asyncio.run(run())


def test_http_timeout_and_disconnect_bridge(modules):
    from fastapi.testclient import TestClient

    reg, sched, server = modules
    b = FakeBackend()
    b.proceed.set()
    s = sched.Scheduler(b, reg.Registry("test", 20, 2, 10))
    with TestClient(server.create_app(s)) as client:
        h = client.post("/states", json={"state": "ready"}).json()["state_id"]
        r = client.post(
            f"/states/{h}/decisions", json={"questions": {"q": "x"}, "caller_timeout_ms": 0}
        )
        assert r.status_code == 504
        assert client.get("/health").json()["cache"]["leases"] == 0

    class Left:
        async def is_disconnected(self):
            return True

    async def run():
        operation = asyncio.Event()
        with pytest.raises(reg.Fault, match="disconnect"):
            await server.connected(Left(), operation.wait())

    asyncio.run(run())


def test_open_loop_phase86_eligibility_and_denominators(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    from dispatch_cases import PHASES, offers
    from dispatch_report import audit_ramp, summarize

    for workload, count in (("handoff", 2), ("verification", 12)):
        events = offers(workload)
        decisions = [e for e in events if e["kind"] != "cold"]
        assert len({e["state"] for e in decisions}) == count
        assert len(decisions) == 96 and sum(bool(e["withdraw"]) for e in decisions) == 4
        assert [e["at"] for e in events] == sorted(e["at"] for e in events)
        for phase in PHASES:
            assert len({e["name"] for e in decisions if e["phase"] == phase}) == 24
        rows = [
            dict(
                name=e["name"],
                kind=e["kind"],
                phase=e["phase"],
                at=e["at"],
                lag_ms=0,
                latency_ms=1,
                status="withdrawn" if e.get("withdraw") else "rejected",
            )
            for e in events
        ]
        run = dict(
            workload=workload,
            policy="fifo",
            repeat=0,
            initial={"entries": count},
            seconds=12,
            rows=rows,
        )
        audited = audit_ramp(run, {})
        scores = summarize([r for r in audited if r["kind"] != "cold"], 12)
        assert scores["offered"] == 96 and scores["rejected"] == 92 and scores["withdrawn"] == 4
        assert scores["attainment"] == scores["goodput"] == 0
        run["rows"][-1] = run["rows"][0]
        with pytest.raises(ValueError, match="identity"):
            audit_ramp(run, {})


def test_dispatch_shape_drift_and_class_goodput(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    from dispatch_report import compare, summarize

    a = dict(choice="a", probabilities={"a": 0.501, "b": 0.499})
    b = dict(choice="b", probabilities={"a": 0.499, "b": 0.501})
    change = compare(a, b, ["a", "b"])
    assert change["changed"] and change["reference_margin"] == pytest.approx(0.002)
    assert change["max_delta"] == pytest.approx(0.002)
    row = dict(status="ok", correct=1, won=1, queue_ms=3, service_ms=40, latency_ms=43, **change)
    score = summarize([row, row | dict(won=0, latency_ms=900)], 4)
    assert score["goodput"] == 0.25 and score["attainment"] == 0.5
