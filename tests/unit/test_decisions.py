from pathlib import Path

import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import decision_cases
    import decision_report
    import decision_trial

    return decision_cases, decision_trial, decision_report


class WordTokenizer:
    def encode(self, text, *, add_special_tokens):
        class Encoding:
            ids = list(range(len(text.split())))

        return Encoding()


def test_matched_distinct_states_and_gold(bench):
    cases, _, _ = bench
    shape = (1024, 16, 64, 4)
    tok = WordTokenizer()
    payload, gold = cases.case(shape, 0, tok)
    assert len(payload["state"].split()) == 1024
    assert cases.case(shape, 0, tok) == (payload, gold)
    assert cases.case(shape, 1, tok)[0]["state"] != payload["state"]
    assert len(cases.dimensions()) == 256
    assert len(list(cases.corpus())) == len({x[0] for x in cases.corpus()}) == 60
    for q, answer in zip(payload["questions"].values(), gold, strict=True):
        assert answer in q["criteria"] and len(q["criteria"]) == 64


def test_constrained_distributions_and_invalid_answers(bench):
    cases, trial, report = bench
    payload, gold = cases.control(1)
    data = {
        "usage": {"prompt_tokens": 25},
        "choices": [
            {
                "logprobs": {
                    "tokens": ["token_id:3"],
                    "top_logprobs": [{"token_id:3": -8.0, "token_id:7": -9.0}],
                },
            }
        ],
    }
    _, wire = trial.encode("qwen", payload, [3, 7])
    assert wire["allowed_token_ids"] == wire["logprob_token_ids"] == [3, 7]
    answers, usage = trial.decode("qwen", payload, data, [3, 7])
    assert usage == 25 and answers[0]["choice"] == "calendar"
    result = report.scores([(answers[0], gold[0])])
    assert result["accuracy"] == 1
    assert result["brier"] == pytest.approx(2 * result["ece"] ** 2)
    del data["choices"][0]["logprobs"]["top_logprobs"][0]["token_id:7"]
    with pytest.raises(KeyError):
        trial.decode("qwen", payload, data, [3, 7])
    for probs in ({"a": 0.9}, {"a": 0.1, "b": 0.1}, {"a": float("nan"), "b": 1}):
        with pytest.raises(ValueError):
            trial.validate("a", probs, ["a", "b"])


def test_controls_match_phase_one(bench):
    import trial

    cases, _, _ = bench
    for n in (1, 2):
        assert cases.control(n)[0] == trial.decision(n)


def test_reducer_keeps_refusals_and_rejects_duplicate_lanes(bench, monkeypatch, tmp_path):
    cases, trial, report = bench
    monkeypatch.setitem(cases.CONFIG, "clients", [2])
    monkeypatch.setitem(cases.CONFIG, "control_repeats", 0)
    monkeypatch.setattr(report, "dimensions", lambda: [(1024, 1, 2, 2)])
    monkeypatch.setattr(report, "corpus", lambda: [])
    folder = tmp_path / "decider"
    folder.mkdir()

    def row(name, n, failed=False):
        result = dict(id=name, digest="a" * 64, gold=["yes"] * n, latency_ms=10)
        if failed:
            result["error"] = "HTTP 503"
        else:
            result.update(
                input_tokens=100,
                answers=[dict(keys=["yes", "no"], choice="yes", probabilities=[0.8, 0.2])] * n,
            )
        return result

    trial.save(
        folder / "anchor-2.json",
        [dict(seconds=1, rows=[row(f"anchor-2-{i}-{j}", 4) for j in range(2)]) for i in range(3)],
    )
    for name in ("quality", "control-1", "control-2"):
        trial.save(folder / f"{name}.json", [])
    filename = folder / "grid-1024-1-2-2.json"
    data = dict(
        shape=[1024, 1, 2, 2],
        seconds=2,
        rows=[row("1024-1-2-2-0", 1), row("1024-1-2-2-1", 1, True)],
    )
    trial.save(filename, data)
    tables = {k: [] for k in ("anchors", "grid", "errors", "controls", "quality", "labels")}
    report.reduce_arm(tmp_path, "decider", tables)
    (result,) = tables["grid"]
    assert (result["completed"], result["offered"], result["decisions_s"]) == (1, 2, 0.5)
    assert tables["errors"][0]["error"] == "HTTP 503"
    data["rows"][1]["id"] = data["rows"][0]["id"]
    trial.save(filename, data)
    with pytest.raises(ValueError, match="Unexpected or duplicate"):
        report.reduce_arm(tmp_path, "decider", tables)


def test_split_preserves_state_order_choices_and_gold(bench):
    cases, trial, _ = bench
    payload, gold = cases.control(2)
    result = trial.projections("request", payload, gold)
    assert [i for i, _, _ in result] == ["request-tool", "request-intent"]
    assert all(p["state"] == payload["state"] for _, p, _ in result)
    assert [list(p["questions"].values())[0] for _, p, _ in result] == list(
        payload["questions"].values()
    )
    assert [a for _, _, [a] in result] == gold


def test_representation_report_matches_primary_and_keeps_split_disagreement(bench, tmp_path):
    import decision_representation_report as representation

    _, trial, _ = bench
    primary = tmp_path / "primary"
    other = tmp_path / "diagnostic"
    for folder in (primary, other):
        (folder / "qwen").mkdir(parents=True)
    answer = dict(keys=list("abcdefgh"), choice="a", probabilities=[0.8] + [0.2 / 7] * 7)
    changed = dict(keys=list("abcdefgh"), choice="b", probabilities=[0.15, 0.7] + [0.15 / 6] * 6)
    for length in (1024, 16384):
        for n in (4, 16):
            group = f"{length}-{n}-8-4"
            original = []
            for lane in range(4):
                name = f"{group}-{lane}"
                row = dict(
                    id=name, digest="b" * 64, gold=["a"] * n, answers=[answer] * n, input_tokens=200
                )
                original.append(row)
                parts = [
                    dict(
                        rows=[
                            dict(
                                id=f"{name}-ticket{i + 1}",
                                gold=["a"],
                                answers=[changed],
                                input_tokens=150,
                            )
                        ]
                    )
                    for i in range(n)
                ]
                trial.save(
                    other / "qwen" / f"representation-{name}.json",
                    dict(
                        shape=[length, n, 8, 4],
                        lane=lane,
                        order=["joint", "split"] if lane % 2 == 0 else ["split", "joint"],
                        joint=dict(rows=[row], seconds=1),
                        split=parts,
                        split_seconds=3,
                    ),
                )
            trial.save(primary / "qwen" / f"grid-{group}.json", dict(rows=original))
    out = tmp_path / "tables"
    representation.compare(primary, other, out)
    import csv

    with (out / "representation.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 32
    assert all(float(r["accuracy"]) == (r["mode"] == "joint") for r in rows)
    name = other / "qwen" / "representation-1024-4-8-4-0.json"
    data = representation.load(name)
    data["joint"]["rows"][0]["digest"] = "c" * 64
    trial.save(name, data)
    with pytest.raises(ValueError, match="primary case"):
        representation.compare(primary, other, out)
