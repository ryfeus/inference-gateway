"""Protocol, failure and packaging tests without a server, credentials or model."""

import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import contract_trial

    return contract_trial


def test_contract_transport(trial):
    offers = list(trial.workload(0))
    assert len(offers) == 52
    assert len({(o.form, o.index) for o in offers}) == 52
    for item in offers:
        assert item.tier in ("urgent", "regular", "interactive")
        for engine in ("sglang", "vllm"):
            _, chat, size = trial.build(engine, "chat", item, None)
            assert size == 0 and chat["messages"] == item.api["messages"]
            for mode in ("tokens", "bare"):
                _, payload, size = trial.build(engine, mode, item, str.encode)
                settings = payload.get("sampling_params", payload)
                assert size and settings["temperature"] == 0
                assert (
                    settings.get("max_new_tokens", settings.get("max_tokens"))
                    == item.api["max_tokens"]
                )
                assert settings["ignore_eos"] == bool(item.api.get("ignore_eos"))
                rule = settings.get("structured_outputs", settings).get("regex")
                if mode == "tokens" and item.answers:
                    assert rule == chat.get("structured_outputs", chat)["regex"]
                    assert all(re.fullmatch(rule, s) for s in item.answers)
                    assert not re.fullmatch(rule, "ILLEGAL")
                else:
                    assert not rule


def test_contract_isolation(trial):
    item = next(trial.workload(0))
    job = trial.Dispatch(trial.translate(item.api, str.encode), "regular", 1000, trial.SCOPE)
    data = dict(dispatch=json.loads(job.dump()), profile=trial.PROFILE, language=["a", "b"])
    for change in (dict(profile="future"), dict(language=["a", "a"]), dict(sampling="silent")):
        with pytest.raises(ValueError):
            trial.bind("vllm", trial.compact(data | change))
    data["dispatch"]["scope"] = "other"
    with pytest.raises(ValueError, match="scope"):
        trial.bind("vllm", trial.compact(data))
    data["dispatch"]["scope"] = trial.SCOPE
    data["dispatch"]["request"]["grammar"] = [[10]]
    with pytest.raises(ValueError, match="token grammar"):
        trial.bind("sglang", trial.compact(data))


def test_contract_delta_failures(trial):
    choice = 'data: {"choices":[{"delta":{"content":"A"},"finish_reason":"stop"}]}'
    usage = 'data: {"choices":[],"usage":{"completion_tokens":1}}'
    end = "data: [DONE]"
    events, _, totals, reason = trial.read_stream([choice, usage, end], False, trial.now())
    assert reason == "stop" and events[0]["text"] == "A" and totals["completion_tokens"] == 1
    for bad in (
        [choice, usage, usage, end],
        [choice, choice, usage, end],
        [choice, end],
        [usage, end],
        [choice, usage],
    ):
        with pytest.raises(ValueError):
            trial.read_stream(bad, False, trial.now())
    native = 'data: {"text":"A","output_ids":[1],"meta_info":{"finish_reason":{"type":"stop"}}}'
    assert trial.read_stream([native, end], True, trial.now())[0][0]["ids"] == [1]
    with pytest.raises(ValueError, match="Duplicate"):
        trial.read_stream([native, native, end], True, trial.now())
    assert trial.read_stream([choice], False, trial.now(), True)[3] == "disconnect"


def test_live_source_bundle(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import run_pair

    path = tmp_path / "src.tar.gz"
    run_pair.archive(path, contracts=True)
    with tarfile.open(path) as source:
        source.extractall(tmp_path, filter="data")
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.path.insert(0,'benchmarks'); import contract_trial as t; "
            "assert len(list(t.workload(0)))==52",
        ],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(["bash", "-n", "scripts/phase16-trial.sh"], cwd=tmp_path, check=True)


def test_contract_goodput_and_drift(trial):
    from contract_report import difference, score, summarize

    offer = next(trial.workload(0))
    correct = next(s for s, k in offer.answers.items() if k in offer.acceptable)
    row = dict(
        index=0,
        form="choice",
        prompt=[1, 2],
        events=[dict(ms=15, text=correct, ids=[3])],
        text=correct,
        usage=dict(prompt_tokens=2, completion_tokens=1),
        reason="stop",
        ms=18,
        frontend_ms=2,
        engine_bytes=100,
        contract_bytes=0,
    )
    ref = dict(index=0, form="choice", tokens=2, sha=trial.digest([1, 2]))
    first = score(row, row, offer, ref)
    late = score(dict(row, ms=offer.budget + 1), row, offer, ref)
    totals = summarize([first, late], 2)
    assert totals["correct"] == 2 and totals["wins"] == 1 and totals["useful_s"] == 0.5
    assert difference([1], [1, 2]) == 2 and difference("ab", "ac") == 2
    with pytest.raises(ValueError, match="prompt"):
        score(dict(row, prompt=[1, 3]), row, offer, ref)
    with pytest.raises(ValueError, match="delta count"):
        score(dict(row, usage=dict(prompt_tokens=2, completion_tokens=2)), row, offer, ref)


def test_parseable_json_can_still_violate_the_contract(trial):
    from contract_report import violation

    _, obj, tool, *_ = trial.workload(0)
    assert violation('{"action":"A"}', obj) == "code_for_name"
    assert violation('{"action":"unlisted"}', obj) == "unlisted_action"
    assert violation('{"name":"other","arguments":{"action":"translate"}}', tool) == "wrong_tool"
    assert violation('{"name":"choose_action","arguments":{}}', tool) == "missing_action"
    assert violation('{"action": "translate"}', obj) == "other_format"
    assert violation('{"action":', obj) == "malformed_json"
