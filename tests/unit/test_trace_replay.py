import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import trace_trial

    return trace_trial


def test_visible_versions_and_labels(trial):
    for trace in trial.TRACES:
        states = []
        for idx, stage in enumerate(trace["stages"]):
            assert stage["after"] == (idx - 1 if idx else None)
            v = trial.snapshot(trace, idx)
            states.append(next(iter(v.values()))["state"])
            isolated = copy.deepcopy(trace)
            isolated["stages"] = isolated["stages"][: idx + 1]
            for q in isolated["stages"][-1]["questions"]:
                q["gold"] = q["illustrative_choice"] = "evaluator-only"
                assert set(q["evidence"]) <= set(v[q["family"]]["visible"])
            assert trial.snapshot(isolated, idx) == v
            if idx:
                assert trial.snapshot(trace, idx, "latest") != v
            if idx == 1:
                earlier = trace["stages"][0]["mutations"][-1][-1]
                assert earlier not in str(v)
        assert len(set(states)) == (1 if trace["layout"] == "immutable" else 3)


def test_single_registration_and_retry(trial):
    cache = trial.Registrations()
    with pytest.raises(ValueError):
        cache.acquire("x", lambda _: int("invalid"))
    entered, release = threading.Event(), threading.Event()
    calls = []

    def register(state):
        calls.append(state)
        entered.set()
        assert release.wait(2)
        return "opaque"

    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(cache.acquire, "x", register)
        assert entered.wait(2)
        b = pool.submit(cache.acquire, "x", register)
        release.set()
        assert a.result()[:2] == ("opaque", True)
        assert b.result()[:2] == ("opaque", False)
    assert calls == ["x"]


@pytest.mark.parametrize("mode", ["fresh", "joint"])
def test_withdrawals_errors_and_parent_barrier(trial, mode):
    trace = copy.deepcopy(trial.TRACES[0])
    trace["stages"][0]["questions"][1]["withdraw_ms"] = 0
    for s in trace["stages"]:
        s["release_ms"] = 0

    class Backend:
        def infer(self, state, questions, mode):
            raise RuntimeError("POST reference returned 503, expected 200")

        def stats(self, mode):
            return {}

    cell = trial.cohort([trace], "serial", mode, Backend())
    rows = cell["rows"]
    assert len(rows) == 6
    assert rows[1]["status"] == "cancelled" and rows[1]["dispatch_ms"] is None
    assert rows[1]["eligible_ms"] == rows[0]["eligible_ms"]
    assert all(r["status"] == "rejected" for i, r in enumerate(rows) if i != 1)
    assert rows[2]["eligible_ms"] >= rows[0]["stage_end_ms"] >= rows[1]["drain_ms"]


def test_trace_reduction_keeps_failed_and_late_offers(trial):
    from trace_report import assess, policy

    q = {"family": "skill", "gold": "a", "alternatives": ["b"]}

    def row(status, choice, elapsed):
        r = dict(
            trace="a",
            family="skill",
            status=status,
            answer={"choice": choice},
            eligible_ms=20,
            done_ms=20 + elapsed,
        )
        return r | assess(r, q)

    rows = [
        row("ok", "b", 500),
        row("ok", "a", 501),
        row("ok", "c", 2),
        row("rejected", None, 4),
        row("cancelled", "a", 1),
    ]
    totals = policy(rows, 2)
    assert totals["accuracy"] == 2 / 3
    assert (totals["goodput"], totals["attainment"]) == (0.5, 0.2)
    assert totals["correct_on_time"] == 1 and totals["offered"] == 5


def test_reducer_rebuilds_inputs_and_timestamps(trial):
    from trace_report import audit_cell

    class Passing:
        def infer(self, state, questions, mode):
            answers = {}
            for k, q in questions.items():
                choice = next(iter(q["criteria"]))
                answers[k] = dict(
                    choice=choice, probabilities={c: float(c == choice) for c in q["criteria"]}
                )
            return answers, {}

        def stats(self, mode):
            return {}

    tr = trial.TRACES[0]
    cell = trial.cohort([tr], "burst", "joint", Passing())
    cell.update(
        engine="decider",
        mode="joint",
        repeat=0,
        profile="burst",
        workload=tr["workload"],
        temperature="cold",
    )
    assert len(audit_cell(cell, [tr])) == 6
    bad = copy.deepcopy(cell)
    bad["rows"][-1]["payload_sha"] = "wrong"
    with pytest.raises(ValueError, match="Visibility"):
        audit_cell(bad, [tr])
    cell["rows"].pop()
    with pytest.raises(ValueError, match="Missing"):
        audit_cell(cell, [tr])
