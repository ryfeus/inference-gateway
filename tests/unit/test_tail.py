from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture
def tail(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import tail_cases

    return tail_cases


def test_only_peak_registration_changes(tail):
    runs = list(tail.trials())
    assert len(set(runs)) == len(runs) == 24
    for w, c, _ in runs:
        events = tail.schedule(w, c)
        expected = tail.schedule(w, "tie")

        def keep(group):
            return [e for e in group if e["name"] != "peak-0"]

        assert keep(events) == keep(expected)
        assert len({tail.key(e) for e in events}) == len(events)
        peak = [e["at"] for e in events if e["name"] == "peak-0"]
        assert peak == ([] if c == "omit" else [6100 + tail.SHIFTS[c]])


def test_bucket_and_dispatch_deadline(tail):
    from fleet_calibration import Curves
    from fleet_sim import Offer, Simulation

    fit = Curves()
    a = Offer("urgent", 0, "dec", "urgent", "v1", 1037, due=500)
    b = replace(a, uid="regular", kind="regular", due=1000)
    c = replace(a, uid="incompatible", tokens=1038, key="v2")
    d = replace(a, uid="waiting", at=6, due=75)
    e = replace(d, uid="withdraw", withdraw=10)
    f = replace(d, uid="after-cutoff", withdraw=30)
    s = Simulation(fit, ["dec"], match_priority=True, dispatch_margin_ms=50)
    s.run([a, b, c, d, e, f], seed=[a.obj, c.obj])
    assert [s.jobs[k].batch for k in ["urgent", "regular", "incompatible"]] == [1, 1, 1]
    assert s.jobs["waiting"].finish == 31 and s.jobs["waiting"].status == "expired"
    assert s.jobs["withdraw"].finish == 16 and s.jobs["withdraw"].status == "withdrawn"
    assert s.jobs["after-cutoff"].finish == 31 and s.jobs["after-cutoff"].status == "expired"
    assert s.jobs["urgent"].won


def test_tail_control_matches_archived_phase12(tail):
    import csv

    from fleet_calibration import Curves
    from tail_model import predict

    fit = Curves()
    with Path("results/2026-12-11-simulated-fleet/holdouts.csv").open() as f:
        for r in csv.DictReader(f):
            if r["track"] == "dec" and r["metric"] == "p95_ms":
                sim = predict(fit, None, r["case"], "tie", {}, None, "phase12")
                values = sorted(
                    j.finish - j.offer.at
                    for j in sim.jobs.values()
                    if j.offer.kind != "cold" and j.status == "ok"
                )
                assert values[(95 * len(values) - 1) // 100] == pytest.approx(float(r["simulated"]))


def test_p95_threshold_is_discrete(tail):
    from tail_report import tail_stats

    data = [
        dict(
            kind="regular",
            phase="peak",
            name=str(i),
            status="ok",
            latency_ms=t,
            queue_ms=t - 60,
            service_ms=60,
        )
        for i, t in enumerate([260] * 72 + [820] * 4)
    ]
    assert tail_stats(data)["rank"] == 73
    assert tail_stats(data)["p95_ms"] == 820
    data[-1]["status"] = "expired"
    assert tail_stats(data)["over_500"] == 3
    assert tail_stats(data)["p95_ms"] == 260


def test_audit_cancelled_and_incompatible_batches(tail):
    from tail_report import audit_batches

    events = [dict(phase="low", name=k, at=0, kind="urgent") for k in ("one", "two")]
    items = [tail.key(e) for e in events]
    lengths = dict(one=99, two=99)
    batch = dict(dispatch=5, start=5, end=55, items=items)
    run = dict(
        seconds=0.08,
        admitted=[[k, 1] for k in items],
        batches=[batch],
        rows=[
            dict(
                **events[0],
                status="ok",
                timing=dict(dispatch=5, batch_requests=2, queue_ms=4, service_ms=49),
            ),
            dict(**events[1], status="withdrawn"),
        ],
    )
    assert len(audit_batches(run, events, lengths)) == 2
    with pytest.raises(ValueError, match="Incompatible"):
        audit_batches(run, events, dict(lengths, two=98))
    with pytest.raises(ValueError, match="Incompatible"):
        audit_batches(run, [events[0], dict(events[1], kind="regular")], lengths)
    with pytest.raises(ValueError, match="duplicate admission"):
        audit_batches(dict(run, admitted=run["admitted"] * 2), events, lengths)
    with pytest.raises(ValueError, match="duplicate dispatch"):
        audit_batches(dict(run, batches=[dict(batch, items=[items[0]] * 2)]), events, lengths)
    with pytest.raises(ValueError, match="Missing successful"):
        audit_batches(dict(run, batches=[]), events, lengths)
    with pytest.raises(ValueError, match="Overlapping"):
        audit_batches(dict(run, batches=[batch, dict(batch, dispatch=6)]), events, lengths)


def test_peak_release_can_reorder_dispatch(tail):
    from fleet_calibration import Curves
    from tail_model import predict

    fit = Curves()
    for condition in ("early", "tie", "late"):
        sim = predict(fit, None, "handoff", condition, {}, None, "phase12")
        cold = sim.jobs["peak/peak-0"]
        questions = [
            j
            for j in sim.jobs.values()
            if j.offer.kind == "urgent" and j.offer.at == 6100 and j.start is not None
        ]
        assert any(j.start < cold.start for j in questions) == (condition == "late")


def test_archived_fifo_survivors_and_priorities(tail):
    from fleet_calibration import Curves
    from tail_report import historical

    pairs = []
    history = historical(Curves(), pairs)
    assert len(pairs) == 4 * 96
    for r in history:
        if r["workload"] == "handoff":
            assert r["measured_over_500"] == r["needed_over_500"] == 4
            assert r["simulated_over_500"] == 2
            assert r["measured_common_ms"] < 500 < r["measured_p95_ms"]
        else:
            assert r["common_n"] == r["measured_n"] == r["simulated_n"]
            assert r["status_changes"] == 0
            recovery = [
                x
                for x in pairs
                if x["workload"] == "verification"
                and x["repeat"] == r["repeat"]
                and x["offer"].startswith("recovery/")
                and x["offer"].endswith(("-tool", "-escalation"))
            ]
            assert len(recovery) == len({x["actual_dispatch"] for x in recovery}) == 8
            assert all(x["phase12_width"] == 2 for x in recovery)


def test_portable_replay_and_input_integrity(tail, tmp_path):
    import json
    import shutil

    from tail_model import Probes
    from tail_report import replay

    original = Path("results/2026-12-11-l4-decision-tail")
    replay(original, tmp_path)
    for table in (
        "historical",
        "historical-pairs",
        "comparisons",
        "runs",
        "pooled",
        "batches",
        "admission",
        "validation",
        "pairs",
    ):
        name = table + ".csv"
        assert (tmp_path / name).read_bytes() == (original / name).read_bytes()
    controls = json.loads((original / "controls.json").read_text())
    probes = controls["calibration"]
    with pytest.raises(ValueError, match="duplicate encode"):
        Probes(probes + [probes[0]])
    shutil.copy(original / "controls.json", tmp_path)
    (tmp_path / "observations.csv").write_text("wrong data")
    with pytest.raises(ValueError, match="Portable input drift"):
        replay(tmp_path, tmp_path)
