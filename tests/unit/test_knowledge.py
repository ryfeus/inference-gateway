from pathlib import Path

import pytest


@pytest.fixture
def guide(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks"))
    import knowledge

    return knowledge


def test_fixed_queries_and_authorized_retrieval(guide):
    qs = guide.questions()
    assert len(qs) == len({q["id"] for q in qs}) == 27
    assert len(guide.DOCS) == 12
    for q in qs:
        rag = guide.select(q, "rag", "field-crew")
        pack = guide.select(q, "pack", "field-crew")
        assert set(q["evidence"]) <= set(rag) <= set(pack)
        assert len(rag) == 2 and len(pack) == 4
        assert all(guide.DOCS[name]["domain"] == q["domain"] for name in pack)
        if q["domain"] != "wetland":
            with pytest.raises(PermissionError):
                guide.select(q, "rag", "wetland-crew")


def test_compatibility_and_evidence_scoring(guide):
    base = ["model", "tokenizer", "base", "field-crew", guide.CORPUS_DIGEST]
    original = guide.namespace(*base)
    for i, value in enumerate(
        ["new-model", "new-tokenizer", "adapter", "wetland-crew", "new-version"]
    ):
        changed = list(base)
        changed[i] = value
        assert guide.namespace(*changed) != original
    assert guide.namespace(*base) == original
    with pytest.raises(ValueError):
        guide.namespace("m", "t", "base", "unrecognized")
    pair = guide.questions()[1]
    swapped = " ".join(reversed(pair["answer"].split()))
    result = guide.score(pair, pair["evidence"][:1], swapped)
    assert (result["exact"], result["f1"], result["recall"], result["precision"]) == (
        False,
        1.0,
        0.5,
        1,
    )
    missing = next(q for q in guide.questions() if not q["evidence"])
    assert guide.score(missing, [], "unknown.") == dict(
        exact=True, f1=1.0, recall=None, precision=None
    )
