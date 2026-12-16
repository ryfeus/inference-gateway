"""Costs stay offline and include rejected and abandoned offers."""

import csv
import gzip
from pathlib import Path

import pytest


@pytest.fixture
def cost(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import cost_report

    return cost_report


def test_arithmetic_and_zero_wins(cost):
    price = cost.unit_cost(1800, 2, 10, 3, 60)
    assert price["compute_usd"] == 0.9776
    assert price["usd_per_answer"] == pytest.approx(0.9776 / 3)
    assert price["usd_per_1k_tokens"] == pytest.approx(0.9776 / 0.06)
    assert price["attainment"] == 0.3 and price["s3_usd"] is None
    assert cost.unit_cost(60, 1, 5, 0, 0)["usd_per_answer"] is None
    for invalid in [(0, 1, 2, 2, 2), (1, 1, 2, 3, 3), (1, 2, 1, 0, 2)]:
        with pytest.raises(ValueError):
            cost.unit_cost(*invalid)


def test_archive_groups_unique_and_class_drain(cost):
    from cost_archives import aggregate

    offers = [(0, "hot", 1, 10, 40, [1, 2]), (1, "other", 0, 0, None, [])]
    group = ("trace", "guard", 0, "group", 5, offers)
    data = list(aggregate("15", [group]))
    assert len(data) == 6 and all(r["seconds"] == 5 for r in data)
    assert sum(r["wins"] for r in data if r["kind"] == "other") == 0
    with pytest.raises(ValueError, match="Duplicate"):
        list(aggregate("15", [group, group]))
    with pytest.raises(ValueError, match="logical"):
        list(aggregate("15", [(*group[:-1], offers * 2)]))


def test_verified_ledger(cost):
    with gzip.open(cost.PORTABLE, "rt") as f:
        rows = list(csv.DictReader(f))
    data = cost.price(rows)
    a, b, n, saving = cost.controls(data)
    assert (a["offers"], a["wins"], b["offers"], b["wins"], n) == (108, 29, 108, 52, 3)
    assert round(saving, 1) == 58.3 and b["tokens"] == 45586
    assert (
        sum(
            r["wins"]
            for r in data
            if r["phase"] == "19" and r["kind"] == "all" and r["repeat"] == "pooled"
        )
        > 0
    )
    with pytest.raises(ValueError, match="Missing repeat"):
        cost.price(rows[1:])
    with pytest.raises(ValueError, match="Duplicate"):
        cost.price(rows + rows[:1])
    with pytest.raises(ValueError, match="Pooled"):
        cost.price([dict(rows[0], tokens="220"), *rows[1:]])


def test_phase23_counts_and_teardown_gate(cost, tmp_path):
    import json
    import shutil

    current = cost.BATCHED
    extra, meta = cost.batch_costs(current)
    assert meta["groups"] == 414 and len(meta["manifests"][0]) == 2
    with gzip.open(cost.PORTABLE, "rt") as f:
        merged = cost.price(list(csv.DictReader(f)) + extra, batched=True)
    groups = [
        r for r in merged if r["phase"] == "23" and r["kind"] == "all" and r["repeat"] == "pooled"
    ]
    assert len(groups) == 130 and sum(r["offers"] for r in groups) == 44262
    assert all(r["hosts"] == 2 for r in groups)
    assert sum(r["wins"] for r in groups if r["workload"].startswith("C-kill-")) == 48
    shutil.copyfile(current / "costs.csv", tmp_path / "costs.csv")
    meta["lifecycle"]["remaining"]["volumes"] = 1
    (tmp_path / "provenance.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="teardown"):
        cost.batch_costs(tmp_path)
    meta["lifecycle"]["remaining"]["volumes"] = 0
    meta["lifecycle"]["seconds_from_clock"][0] = 14401
    (tmp_path / "provenance.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="teardown"):
        cost.batch_costs(tmp_path)
    (tmp_path / "costs.csv").write_text("")
    with pytest.raises(ValueError, match="ledger"):
        cost.batch_costs(tmp_path)
