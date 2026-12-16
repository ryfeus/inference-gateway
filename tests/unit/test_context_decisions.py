import copy
from itertools import groupby
from pathlib import Path

import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import context_report
    import context_trial
    import decision_context

    return context_trial, decision_context, context_report


class Words:
    def encode(self, s, *, add_special_tokens):
        assert not add_special_tokens
        self.ids = s.split()
        return self


def test_temporal_split_labels_and_same_evidence(bench):
    trial, context, _ = bench
    examples = list(trial.agent_cases())
    assert len({s["id"] for s in examples}) == len(examples) == 36
    assert len({(s["family"], s["split"]) for s in examples}) == 12
    for _, it in groupby(examples, key=lambda s: s["trace"]):
        initial, changed = it
        assert initial["split"] == changed["split"]
        assert initial["gold"] != changed["gold"]
        assert initial["observations"] == changed["observations"][: len(initial["observations"])]
        assert changed["predecessor"] == initial["version"] and initial["predecessor"] is None
        states = []
        for step in (initial, changed):
            assert step["gold"] in step["criteria"]
            assert list(step["criteria"]) == list(initial["criteria"])
            outputs = {}
            for policy in context.POLICIES:
                payload, ids = context.build(step, policy, Words(), trial.SETTINGS)
                blind = {k: v for k, v in step.items() if k not in ("gold", "evidence")}
                assert (payload, ids) == context.build(blind, policy, Words(), trial.SETTINGS)
                assert list(payload["questions"]["action"]["criteria"]) == list(step["criteria"])
                outputs[policy] = payload, ids
            full, fids = outputs["full"]
            split, sids = outputs["immutable"]
            assert fids == sids and set(step["evidence"]) <= set(fids)
            assert full["state"] + "\n" + step["question"] == (
                split["state"] + "\n" + split["questions"]["action"]["instructions"]
            )
            assert len(outputs["recent"][0]["state"].split()) <= trial.SETTINGS["recent_tokens"]
            assert len(outputs["retrieved"][1]) <= trial.SETTINGS["retrieval_events"]
            assert outputs["summary"][1] == list(step["evidence"])
            states.append(split["state"])
        assert states[0] == states[1]


def test_registered_sessions_include_failed_offers_and_cold_cost(bench, monkeypatch):
    trial, _, report = bench
    steps = list(trial.agent_cases())[:2]
    calls = []

    def register(text):
        calls.append("register")
        return dict(ms=8, result=dict(state_id="local", status="encoded", bytes=48))

    def query(h, qs):
        calls.append("query")
        if calls.count("query") == 2:
            raise TimeoutError("timed out")
        gold = steps[0]["gold"]
        probs = {k: float(k == gold) for k in qs["action"]["criteria"]}
        return dict(
            result=dict(
                answers=dict(action=dict(choice=gold, probabilities=probs)),
                timing={"service_ms": 4},
            )
        )

    monkeypatch.setattr(trial, "register", register)
    monkeypatch.setattr(trial, "query", query)
    monkeypatch.setattr(trial, "delete", lambda h: calls.append("delete"))
    g = trial.one_trace(steps, "immutable", "registered", Words(), [])
    assert calls == ["register", "query", "query", "delete"]
    assert "registration" in g["rows"][0] and "registration" not in g["rows"][1]
    assert g["seconds"] >= sum(r["latency_ms"] for r in g["rows"]) / 1000
    for r in g["rows"]:
        r["evidence_recall"] = 1
    stats = report.summarize(g["rows"], 2)
    assert (stats["goodput"], stats["attainment"], stats["errors"]) == (0.5, 0.5, 1)
    g["rows"][0]["latency_ms"] = steps[0]["slo_ms"] + 1
    assert report.summarize(g["rows"], 2)["goodput"] == 0


def test_paired_inputs_and_missing_sessions(bench, tmp_path):
    trial, _, report = bench
    meta = dict(fixture_sha256=report.hashlib.sha256(trial.FIXTURE.read_bytes()).hexdigest())
    trial.save(tmp_path / "metadata.json", meta)
    with pytest.raises(ValueError, match="Missing"):
        report.records(tmp_path, "decider")
    row = dict(
        id="t/v1",
        digest="a",
        version=1,
        family="tool",
        gold="a",
        slo_ms=50,
        evidence_recall=1,
        latency_ms=1,
        raw_state_tokens=20,
        instruction_tokens=10,
        answer=dict(keys=["a", "b"], choice="a", probabilities=[0.505, 0.495]),
    )
    ref = dict(repeat=0, policy="full", mode="fresh", rows=[row])
    reg = copy.deepcopy(ref)
    reg["mode"] = "registered"
    reg["rows"][0]["answer"].update(choice="b", probabilities=[0.499, 0.501])
    result = report.paired([ref, reg])
    assert result[1]["near_tie"] and not result[1]["correct"]
    assert result[1]["max_abs_vs_full"] == pytest.approx(0.006)
    reg["rows"][0]["digest"] = "different"
    with pytest.raises(ValueError, match="Mismatched"):
        report.paired([ref, reg])


def test_prefix_cache_attribution_requires_native_usage(bench, monkeypatch):
    import io
    import json

    trial, _, _ = bench
    step = next(trial.agent_cases())
    payload, _ = trial.build(step, "full", Words(), trial.SETTINGS)
    data = {
        "choices": [
            {
                "logprobs": {
                    "tokens": ["token_id:3"],
                    "top_logprobs": [{f"token_id:{i}": -float(abs(i - 3)) for i in (1, 2, 3, 4)}],
                }
            }
        ],
        "usage": {"prompt_tokens": 80, "prompt_tokens_details": {"cached_tokens": 64}},
    }
    monkeypatch.setattr(
        trial.urllib.request, "urlopen", lambda req, timeout: io.BytesIO(json.dumps(data).encode())
    )
    answer, usage = trial.qwen(payload, [1, 2, 3, 4], "on")
    assert answer["choice"] == list(step["criteria"])[2] and usage["cached_tokens"] == 64
    with pytest.raises(ValueError, match="cached_tokens"):
        trial.qwen(payload, [1, 2, 3, 4], "off")
    data["usage"]["prompt_tokens_details"] = {}
    with pytest.raises(ValueError, match="cached_tokens"):
        trial.qwen(payload, [1, 2, 3, 4], "on")
