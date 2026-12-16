import copy
from pathlib import Path

import pytest


@pytest.fixture
def report(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import generative_decision_report

    return generative_decision_report


def test_model_identity_and_cold_accounting(report):
    off = dict(
        model="qwen35",
        revision="abc",
        cache="off",
        tokenizer_sha256="def",
        codes=list(range(64)),
        config_sha256="aaa",
        fixture_sha256="fff",
        versions={"vllm": "pinned"},
    )
    on = dict(off, cache="on")
    report.check_metadata(off, on, "qwen35", "abc")
    with pytest.raises(ValueError, match="tokenizer"):
        report.check_metadata(off, dict(on, tokenizer_sha256="changed"), "qwen35", "abc")
    with pytest.raises(ValueError, match="identity"):
        report.check_metadata(off, on, "qwen3", "abc")
    row = report.timings("decider", "same", 1024, 2, 0, ["a", "b"], ["a", "c"], 0.2, 150, 1)
    assert row["cold_inclusive_s"] == pytest.approx(0.35) and row["correct"] == 1


def test_cache_pairs_match_prompt_bytes_and_allow_model_tokenization(report):
    r = dict(
        id="test/v1",
        family="tool",
        version=1,
        digest="payload",
        gold="a",
        slo_ms=500,
        latency_ms=450,
        prompt_tokens=100,
        cached_tokens=0,
        prompt_sha256="prompt",
        evidence_recall=1,
        answer=dict(keys=["a", "b"], choice="a", probabilities=[0.6, 0.4]),
    )
    groups = [
        dict(model=m, mode=mode, policy="full", repeat=0, rows=[dict(r, prompt_tokens=t)])
        for m, t in (("qwen3", 100), ("qwen35", 98))
        for mode in ("off", "on")
    ]
    groups[-1]["rows"][0]["answer"] = dict(keys=["a", "b"], choice="b", probabilities=[0.49, 0.51])
    data = report.agent_outcomes(groups)
    assert sum(x["on_time_correct"] for x in data) == 3
    assert max(x["max_delta_vs_uncached"] for x in data) == pytest.approx(0.11)
    bad = copy.deepcopy(groups)
    bad[-1]["rows"][0]["prompt_sha256"] = "different"
    with pytest.raises(ValueError, match="Rendered"):
        report.agent_outcomes(bad)
    groups[-1]["rows"][0]["prompt_tokens"] = 100
    with pytest.raises(ValueError, match="Token count"):
        report.agent_outcomes(groups)


def test_cohort_registers_once_per_state_and_releases_on_error(report, monkeypatch, tmp_path):
    import decider_controls as driver

    def case(shape, lane, tok):
        return dict(state=str(lane), questions={"ticket1": {"criteria": {"a": "A", "b": "B"}}}), [
            "a"
        ]

    deleted = []
    monkeypatch.setattr(driver, "case", case)
    monkeypatch.setattr(
        driver, "register", lambda text: dict(ms=1, result=dict(state_id=text, status="encoded"))
    )
    monkeypatch.setattr(driver, "delete", deleted.append)

    def group(tasks, parallel=False):
        return dict(seconds=0.01, rows=[{"shape": len(tasks)}] * len(tasks))

    monkeypatch.setattr(driver, "group", group)
    driver.cohort(tmp_path, None, 1024, 1)
    mixed = report.load(tmp_path / "mixed-1024-1.json")
    assert mixed["registration_client_ms"] == 4 and len(mixed["waves"][0]["rows"]) == 4
    assert deleted == list("0123")

    def fail(*args, **kwargs):
        raise RuntimeError("interrupted cohort")

    monkeypatch.setattr(driver, "group", fail)
    with pytest.raises(RuntimeError, match="interrupted"):
        driver.cohort(tmp_path, None, 1024, 1)
    assert deleted == list("01230123")


def test_registered_crossover_charges_setup_and_requires_sustained_savings(report):
    native = dict(
        registration=dict(client_ms=20),
        modes={
            "single": dict(rows=[{"ms": v} for v in (30, 2, 30, 8)]),
            "serial": dict(rows=[{"ms": v} for v in (4, 10, 5, 6)]),
        },
    )
    row = report.registration_crossover(native, 1024, 4, 0)
    assert row["first_cold_registered_ms"] == 24
    assert row["first_sustained_cumulative_advantage"] == 3
    assert row["registered_cumulative_ms"] == 45
    native["registration"]["client_ms"] = 100
    assert (
        report.registration_crossover(native, 1024, 4, 0)["first_sustained_cumulative_advantage"]
        is None
    )
