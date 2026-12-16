import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def local_modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))


def test_registration_offset_only_moves_peak_and_restores_baseline():
    from tail_cases import OFFSETS, key, registration_offset, schedule

    def offsets(condition):
        return {key(e): e["at"] for e in schedule("handoff", condition)}

    base = offsets("tie")
    for ms in OFFSETS:
        with registration_offset(ms):
            for condition, shift in (("early", -ms), ("late", ms)):
                expected = base.copy()
                expected["peak/peak-0"] += shift
                assert offsets(condition) == expected
            assert offsets("tie") == base
            assert "peak/peak-0" not in offsets("omit")
        assert offsets("late")["peak/peak-0"] == 6115
    with pytest.raises(ValueError), registration_offset(0):
        pass


def test_replay_matches_held_out_offers_and_original_sha():
    from planning_workloads import burst, load_bursts
    from validation_service import design, jobs

    rows = load_bursts(Path("results/2026-12-12-simulated-planning"))
    for rep in range(3):
        assert len(set(design(rep))) == 4
        for level in (1, 2):
            expected = burst(None, "interactive", level, rep, False)
            group = [
                r
                for r in rows
                if r["variant"] == "recurring"
                and r["repeat"] == rep
                and r["pool"] == "interactive"
                and r["level"] == level
            ]
            assert {r["input_sha"] for r in group} == {
                hashlib.sha256(repr(expected).encode()).hexdigest()
            }
            for j, e in zip(jobs(rep, level), expected, strict=True):
                assert (j["uid"], j["kind"], j["at"]) == (e.uid, e.kind, e.at)
                assert (
                    hashlib.sha256(json.dumps(j["payload"]["prompt"]).encode()).hexdigest()
                    == j["sha"]
                )
                assert j["payload"]["max_tokens"] == e.output


def test_block_order_and_duplicate_or_cache_drift():
    from validation_arrivals import matrix, offers, validate_usage

    for rep in range(3):
        seq = list(matrix(rep))
        assert len(seq) == len(set(seq)) == 72
        assert set(Counter((s, p) for _, s, p in seq[::2]).values()) == {6}
    jobs = offers(0, 2, 25)
    after = (
        "vllm:request_success_total 12\nvllm:generation_tokens_total 96\n"
        "vllm:prefix_cache_hits_total 6144\n"
    )
    rows = [
        dict(
            key=j["key"],
            status=200,
            done=True,
            usage=dict(
                prompt_tokens=528,
                completion_tokens=8,
                prompt_tokens_details=dict(cached_tokens=512),
            ),
        )
        for j in jobs
    ]
    data = dict(primed=[6336] * 2, rows=rows, before=[""] * 2, after=[after] * 2)
    validate_usage(data, jobs)
    rows[0]["usage"]["prompt_tokens_details"]["cached_tokens"] = 0
    with pytest.raises(ValueError):
        validate_usage(data, jobs)
    rows[0] = rows[1]
    with pytest.raises(ValueError):
        validate_usage(data, jobs)


def test_measured_delay_excludes_setup_and_charges_whole_slots(tmp_path):
    from validation_planning import move_slots
    from validation_report import transition

    lines = (
        "prepare 0\ndecider_staged 1800000\nstage_generation 1900000\nstaged 2100000\n"
        "to_generation 2120000\ngeneration_ready 2180000\nto_decider 2300000\n"
        "decider_ready 2315000\n"
    )
    (tmp_path / "clock.txt").write_text(lines)
    for name in ("initial", "returned"):
        (tmp_path / f"{name}-health.json").write_text(
            json.dumps(dict(policy="fifo", active=0, queue=0))
        )
    (tmp_path / "config.json").write_text(
        json.dumps(
            dict(
                vllm_config=dict(
                    model_config=dict(dtype="torch.bfloat16"),
                    cache_config=dict(enable_prefix_caching=True),
                    scheduler_config=dict(max_num_seqs=8, max_num_batched_tokens=2048),
                )
            )
        )
    )
    timing = transition(tmp_path, 0)
    assert (timing["to_generation_s"], timing["to_decider_s"]) == (60, 15)
    assert move_slots([timing] * 3) == 1
    assert move_slots([timing, timing, dict(timing, to_decider_s=900.01)]) == 2
    (tmp_path / "clock.txt").write_text(lines.replace("2315000", "2200000"))
    with pytest.raises(ValueError):
        transition(tmp_path, 0)


def test_refuse_incomplete_service_tables():
    from validation_planning import replacements

    row = dict(rep=0, level=1, state="cold", offered=8, wins=2)
    with pytest.raises(ValueError, match="Missing"):
        replacements([row])
    with pytest.raises(ValueError, match="Invalid"):
        replacements([row, row])


def test_validation_gates_require_repeat_support():
    from validation_report import capacity_gate, timing_gate

    data = [
        dict(rep=rep, span=span, added_ms_p95=100)
        for rep in (0, 1, 2, "pooled")
        for span in (0, 25, 100)
    ]
    data[-1]["added_ms_p95"] = 75
    data[2]["added_ms_p95"] = 50
    assert not timing_gate(data)["passed"]
    data[5]["added_ms_p95"] = 99
    assert timing_gate(data)["passed"]
    data[-3]["added_ms_p95"] = 0
    assert not timing_gate(data)["passed"]
    cells = [
        dict(rep=rep, level=level, state=state, offered=8 * level, wins=4, simulated_wins=4)
        for rep in range(3)
        for level in (1, 2)
        for state in ("cold", "retained")
    ]
    cells[1]["wins"] = 8
    assert not capacity_gate(cells)["retention_passed"]
    cells[5]["wins"] = 5
    assert capacity_gate(cells)["retention_passed"]
    cells[0]["simulated_wins"] = 1
    assert not capacity_gate(cells)["cold_within_ten_points"]
