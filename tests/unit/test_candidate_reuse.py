from pathlib import Path
from types import SimpleNamespace


def test_action_cache_boundary_and_edits(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    from candidate_trial import ActionProbe, catalog_sequence

    slots = {}

    class Vectors(list):
        def element_size(self):
            return 4

    class Arena:
        pools = {2: SimpleNamespace(slots=slots)}

        def get(self, namespace, dim, texts, compute):
            missing = [s for s in texts if s not in slots]
            slots.update(zip(missing, compute(missing), strict=True))
            return Vectors(slots[t] for t in texts)

    probe = ActionProbe(Arena())
    encodes = []
    for _, payload, gold in catalog_sequence(8, 0, 1):
        texts = payload["questions"]["action"]["criteria"]
        assert gold in texts
        state_calls = []
        probe.get("v1/state", 2, [payload["state"]], state_calls.extend)
        assert state_calls == [payload["state"]]
        actual = probe.get("v1/action", 2, list(texts.values()), Vectors)
        assert list(actual) == list(texts.values())
        encodes.append(probe.metrics["action_encodes"])
    assert encodes == [8, 0, 0, 1, 8]
    assert probe.metrics["vector_bytes"] == 17 * 2 * 4


def test_reducer_rejects_changed_candidates_and_cache_counts(monkeypatch):
    import pytest

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    from candidate_report import check_row
    from candidate_trial import catalog_sequence
    from decision_cases import fingerprint

    _, payload, gold = next(catalog_sequence(2, 0, 0))
    criteria = payload["questions"]["action"]["criteria"]
    row = dict(
        answer=dict(choice=gold, probabilities={k: float(k == gold) for k in criteria}),
        digest=fingerprint(payload),
        gold=gold,
        action_encodes=2,
        action_hits=0,
        vector_bytes=4096,
        latency_ms=3,
        state_ms=1,
        action_encode_ms=1,
        action_lookup_ms=0.2,
        other_ms=0.1,
        input_tokens=15,
    )
    check_row(row, payload, gold, 2, 2, 512)
    with pytest.raises(ValueError, match="population"):
        check_row(dict(row, action_hits=2), payload, gold, 2, 2, 512)
    with pytest.raises(ValueError, match="candidate order"):
        check_row(
            dict(
                row,
                answer=dict(
                    row["answer"],
                    probabilities=dict(reversed(list(row["answer"]["probabilities"].items()))),
                ),
            ),
            payload,
            gold,
            2,
            2,
            512,
        )
