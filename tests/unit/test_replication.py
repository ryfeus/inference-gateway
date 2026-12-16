import json
from collections import Counter
from pathlib import Path

import pytest


@pytest.fixture
def cases(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import replication_cases

    return replication_cases


def test_paired_arrivals_and_capacity(cases):
    for rep in range(3):
        rows = list(cases.ramp(rep))
        assert Counter(r.kind for r in rows) == dict.fromkeys(cases.CLASSES, 9)
        assert [(r.seq, r.at) for r in rows] == list(
            enumerate(
                [
                    *range(0, 6720, 1680),
                    *range(6720, 11840, 640),
                    *range(11840, 14400, 160),
                    *range(14400, 27840, 1680),
                ]
            )
        )
        assert len({r.key for r in rows if r.shared}) == 8
        assert len({r.key for r in rows if not r.shared}) == 9
        assert rows[19].owner != rows[21].owner and rows[1].key == rows[19].key
        assert [r.limits[0] for r in rows if r.kind == "routing"] == [5000] * 9


def test_no_duplicate_copy_and_failed_prefill_does_not_warm(cases):
    costs = json.loads(cases.FREEZE.read_text())["costs"]
    router = cases.Router("copy", 16384, costs)
    a, b, c = (list(cases.ramp(0))[i] for i in (1, 3, 5))
    [(first, h, _)] = router.place(a, a.at)
    router.finish(first, h, True)
    with pytest.raises(ValueError, match="Duplicate"):
        router.place(a, a.at)
    (_, home, _), (copy, target, _) = router.place(b, b.at)
    assert copy.outputs == 1 and copy.seq == -1 - b.seq and home == h != target
    assert len(router.place(c, c.at)) == 1
    router.finish(copy, target, False)
    assert copy.key not in router.resident[target].entries
    with pytest.raises(ValueError, match="repeated"):
        router.finish(copy, target, True)


def test_simulated_freeze_matches_three_paired_ramps(cases):
    from replication_forecast import Curves, Pair, costs_for

    f = json.loads(cases.FREEZE.read_text())
    curves = Curves()
    for rep in range(3):
        rows = list(cases.ramp(rep))
        costs = costs_for(curves, rows + [r.copy() for r in rows if r.shared])
        for pressure in ("below", "at", "above"):
            for policy in cases.POLICIES:
                model = Pair(curves, policy, cases.SLOTS[pressure] * 1024, costs, rows)
                pred = model.predict(rows)
                assert pred == f["predictions"][f"{pressure}-{rep}"][policy]
                assert pred["offers"] == 36 and not model.bytes
                if policy != "copy":
                    assert pred["copies"] == 0
    assert len(f["controls"]) == 144


def test_both_pending_skip_proactive_copy(cases):
    from dataclasses import replace

    costs = json.loads(cases.FREEZE.read_text())["costs"]
    router = cases.Router("copy", 16384, costs)
    a = list(cases.ramp(0))[1]
    [(first, h, _)] = router.place(a, 0)
    [(second, other, _)] = router.place(replace(a, seq=2), 0)
    assert h != other
    router.finish(second, other, True)
    router.finish(first, h, True)
    assert all(a.key in c.entries for c in router.resident)


def test_dispatch_audit_tracks_callbacks_and_failures(cases):
    from dataclasses import asdict

    from replication_report import FROZEN, digest, score, verify_dispatch

    request = list(cases.ramp(0))[0]
    prompts = {0: ([1] * request.tokens, "A")}
    router = cases.Router("home", 16384, FROZEN["costs"])
    [(_, lane, estimates)] = router.place(request, 0)
    row = dict(
        **asdict(request),
        lane=lane,
        estimates=estimates,
        dispatch=0,
        start=0.4,
        finish=1.4,
        response={"ok": False},
        label="A",
        sha=digest(prompts[0][0]),
    )
    evidence = {"rows": [row], "sequence": [["offer", 0], ["end", 0]]}
    assert verify_dispatch(evidence, [request], prompts, "home", 16) == {0: request}
    failed = score(request, row, None)
    assert failed["won"] == failed["output"] == failed["valid"] == 0
    evidence["sequence"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        verify_dispatch(evidence, [request], prompts, "home", 16)
    evidence["sequence"].extend([["end", 0]] * 2)
    with pytest.raises(ValueError, match="repeated"):
        verify_dispatch(evidence, [request], prompts, "home", 16)
    evidence["sequence"].pop()
    row["lane"] = 1 - lane
    with pytest.raises(ValueError, match="Placement"):
        verify_dispatch(evidence, [request], prompts, "home", 16)


def test_comparison_requires_both_controls_and_metrics_in_same_repeat(cases):
    from replication_report import compare

    def measured(wins, rate):
        return dict(offers=36, wins=wins, rate=rate, evictions=25, computed=94, ttft95_ms=125)

    outcomes = {}
    for arm in cases.SLOTS:
        for repeat in range(3):
            outcomes[arm, repeat, "home"] = measured(25, 1)
            outcomes[arm, repeat, "predicted"] = measured(26 if repeat == 0 else 25, 0.9)
            outcomes[arm, repeat, "copy"] = measured(26, 1 if repeat == 1 else 1.1)
    result = list(compare(outcomes))
    assert [r["passed"] for r in result[:3]] == [0, 0, 1]
    assert not any(r["accepted"] for r in result)
    outcomes["below", 1, "copy"] = measured(26, 1.1)
    assert sum(r["accepted"] for r in compare(outcomes)) == 3


def test_source_counters_are_independent(cases):
    from replication_report import reconcile

    def fixture(cold=0, hit=0):
        n = int(cold > 0)
        return "\n".join(
            (
                f'vllm:prompt_tokens_by_source_total{{source="local_compute"}} {cold}',
                f'vllm:prompt_tokens_by_source_total{{source="local_cache_hit"}} {hit}',
                'vllm:prompt_tokens_by_source_total{source="external_kv_transfer"} 0',
                f"vllm:request_prefill_kv_computed_tokens_sum {32 * n}",
                f"vllm:request_success_total {n}",
                f"vllm:request_generation_tokens_sum {n}",
                f"vllm:generation_tokens_total {n}",
                f"vllm:prefix_cache_hits_total {64 * n}",
                "vllm:num_preemptions_total 0",
                "vllm:request_queue_time_seconds_sum 0",
            )
        )

    items = [dict(ok=True, output=1, prompt=96, hit=64)]
    assert reconcile(fixture(), fixture(32, 64), items)["computed"] == 32
    with pytest.raises(ValueError, match="source"):
        reconcile(fixture(), fixture(96, 0), items)


def test_copy_credit_requires_completed_same_key_and_lane(cases):
    from replication_report import copy_work

    item = dict(key="A", lane=1, full=1, dispatch=10)
    group = [item, dict(item, lane=0), dict(item, key="B"), dict(item, dispatch=4)]
    copy = dict(item, ok=True, finish=5, service=5, prompt=4128, hit=0, output=1)
    costs = copy_work(group, [copy])
    assert costs["later_on_target"] == costs["later_full"] == 1
    assert costs["copy_prompt"] == 4128 and costs["copy_output"] == 1
    assert copy_work(group, [dict(copy, ok=False)])["later_on_target"] == 0


def test_reset_matches_work_and_only_last_decode_can_be_short(cases, tmp_path):
    from replication_report import schedule

    def iteration(i, context, decode):
        return (
            f"Iteration({i}): {int(context > 0)} context requests, {context} context tokens, "
            f"{decode} generation requests, {decode} generation tokens"
        )

    reset = "Successfully reset prefix cache"
    log = tmp_path / "engine.log"
    lines = [
        iteration(0, 1056, 0),
        reset,
        iteration(1, 32, 0),
        reset,
        iteration(2, 0, 1),
        iteration(3, 32, 0),
        reset,
    ]
    log.write_text("\n".join(lines))
    work = [dict(computed=32, output=2, completed=1, policy=p) for p in ("home", "copy")]
    assert schedule(tmp_path, work)["missing_tokens"] == 1
    assert work[0]["reset_delta"] == 1
    lines[2] = iteration(1, 31, 0)
    log.write_text("\n".join(lines))
    with pytest.raises(ValueError, match="Schedule home"):
        schedule(tmp_path, work)
    lines[2] = iteration(1, 32, 0)
    lines.append(iteration(5, 0, 1))
    log.write_text("\n".join(lines))
    with pytest.raises(ValueError, match="Missing iteration"):
        schedule(tmp_path, work)
