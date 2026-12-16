from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
from itertools import pairwise
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import arrival_trial

    return arrival_trial


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_design_balances_order_and_uses_matched_release_times(trial):
    from arrival_trial import BLOCKS, SEEDS, SPANS, WIDTH, design, offers

    for rep in range(len(SEEDS)):
        matrix = list(design(rep))
        assert len(matrix) == len(set(matrix)) == BLOCKS * len(SPANS) * 2
        assert set(Counter((span, path) for _, span, path in matrix[::2]).values()) == {BLOCKS // 2}
        assert all(
            (a, b) == (x, y) and c != z
            for (a, b, c), (x, y, z) in zip(matrix[::2], matrix[1::2], strict=True)
        )
        assert (
            len(
                set(tuple(s for _, s, _ in matrix[i : i + 6 : 2]) for i in range(0, len(matrix), 6))
            )
            == 6
        )
        groups = [offers(rep, 0, s) for s in SPANS]
        for direct, small, large in zip(*groups, strict=True):
            assert direct.pop("at") == 0
            assert small.pop("at") * 4 == large.pop("at")
            assert direct == small == large
        assert len(groups[0]) == WIDTH
        assert Counter(j["home"] for j in groups[0]) == {0: 12, 1: 12}
        assert list(Counter(j["kind"] for j in groups[0]).values()) == [6] * 4
        assert all(
            j["prompt"] != k["prompt"] for j, k in zip(groups[0], offers(rep, 1, 0), strict=True)
        )
        for span in SPANS:
            times = [j["at"] for j in offers(rep, 1, span)]
            assert (min(times), max(times)) == (0, span)


def test_pooled_and_repeat_thresholds_and_all_offers(trial):
    from arrival_report import decision

    data = {
        (rep, span): dict(ttft_p95=10 if span == 0 else 5, all_timely=True)
        for rep in (0, 1, 2, "pooled")
        for span in (0, 25, 100)
    }
    data[0, 100]["ttft_p95"] = 9
    assert decision(data)["passed"]
    data[1, 100]["ttft_p95"] = 5.01
    assert not decision(data)["passed"]
    data[1, 100]["ttft_p95"] = -1
    data["pooled", 100]["all_timely"] = False
    assert not decision(data)["passed"]
    data["pooled", 100]["all_timely"] = True
    data["pooled", 0]["ttft_p95"] = 0
    assert not decision(data)["passed"]


@pytest.mark.anyio
async def test_measure_real_pair_and_reject_capture_drift(trial):
    from arrival_report import measure, subtract

    results = {}
    with ExitStack() as stack:
        urls = [stack.enter_context(trial.responder()) for _ in range(2)]
        gateway = stack.enter_context(trial.serve(urls, 0))
        async with (
            httpx.AsyncClient(trust_env=False) as client,
            httpx.AsyncClient(trust_env=False) as control,
        ):
            for path in trial.PATHS:
                data = await trial.wave(client, control, urls, gateway, 0, 0, 25, path)
                rows, info = measure(data, 0, 0, 25, path)
                assert info["wins"] == 24 and 1 <= info["peak"] <= 24
                results[path] = rows
    deltas = list(subtract(results["forward"], results["direct"]))
    assert len(deltas) == 24
    assert all(a["seq"] + 1 == b["seq"] for a, b in pairwise(deltas))
    for fault, pattern in (
        ("dup", "Duplicate"),
        ("sha", "Mismatched"),
        ("at", "Shifted"),
        ("body", "Invalid stream"),
        ("lane", "Mismatched"),
    ):
        broken = deepcopy(data)
        if fault == "dup":
            broken["responders"][0].append(broken["responders"][0][0])
        elif fault == "sha":
            broken["responders"][1][0]["body"] = "different"
        elif fault == "at":
            broken["rows"][0]["at"] += 0.01
        elif fault == "lane":
            broken["responders"].reverse()
        else:
            broken["rows"][0]["events"].pop()
        with pytest.raises(ValueError, match=pattern):
            trial.validate(broken, 0, 0, 25, "forward")
