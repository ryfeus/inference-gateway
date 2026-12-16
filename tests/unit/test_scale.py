"""Offline Phase 26 fixtures. No credentials, model download or GPU."""

import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest


@pytest.fixture
def trial(monkeypatch):
    for folder in ("benchmarks", "scripts"):
        monkeypatch.syspath_prepend(str(Path(folder).resolve()))
    import scale_trial

    return scale_trial


def test_scale_power_of_two_and_reserved_block(trial):
    assert trial.layout(4801)["slots"] == 76800
    assert trial.layout(4801)["scaled"] == 49152
    assert trial.layout(4801)["burst"] == 8192
    assert trial.layout(4800)["scaled"] == 49136
    assert trial.layout(1537)["lengths"] == [4096, 8192, 16384]
    assert trial.layout(1537)["burst"] == 4096
    for count in (None, 1, 10, 1152, True):
        with pytest.raises(ValueError):
            trial.layout(count)
    assert {tuple(trial.order(i)) for i in range(3)} == {
        ("unbounded", "original", "scaled"),
        ("original", "scaled", "unbounded"),
        ("scaled", "unbounded", "original"),
    }


def test_reject_wrong_engine_or_unmatched_capacity(trial):
    model = dict(dtype="torch.bfloat16", quantization="fp8", enforce_eager=True, max_model_len=8448)
    cache = dict(block_size=16, num_gpu_blocks=4801, enable_prefix_caching=False)
    sc = dict(
        max_num_seqs=8, max_num_batched_tokens=16384, enable_chunked_prefill=False, policy="fcfs"
    )
    info = dict(model_config=model, cache_config=cache, scheduler_config=sc)
    original = trial.settings(info, "16384")
    cache["kv_cache_memory_bytes"] = original["allocation"]
    sc.update(max_num_batched_tokens=2048, enable_chunked_prefill=True)
    assert trial.settings(info, "2048", original) == original
    with pytest.raises(ValueError):
        trial.settings(info, "unsupported", original)
    cache["num_gpu_blocks"] -= 1
    with pytest.raises(ValueError, match="allocation"):
        trial.settings(info, "2048", original)
    cache["num_gpu_blocks"] += 1
    model["quantization"] = None
    with pytest.raises(ValueError, match="Unexpected"):
        trial.settings(info, "2048", original)


def test_host_transfer_needs_disjoint_hits_and_chunks(trial):
    from scale_report import verified_tier

    receipt = dict(
        requests=1,
        prompt_tokens=4112,
        output_tokens=32,
        local_hit_tokens=0,
        external_hit_tokens=4096,
        computed_prefill_tokens=16,
        api_cached_tokens=4096,
        preemptions=0,
        host_tier_hit_tokens=4096,
        host_chunks_loaded=16,
    )
    assert verified_tier("lmcache", 4096, receipt)
    assert not verified_tier("unknown", 4096, receipt)
    for field in (
        "host_tier_hit_tokens",
        "host_chunks_loaded",
        "computed_prefill_tokens",
        "external_hit_tokens",
        "api_cached_tokens",
        "local_hit_tokens",
    ):
        assert not verified_tier("lmcache", 4096, dict(receipt, **{field: None}))
    gpu = dict(receipt, local_hit_tokens=4096, external_hit_tokens=0, host_chunks_loaded=0)
    assert verified_tier("native", 4096, gpu)
    assert not verified_tier("lmcache", 4096, gpu)
    off = dict(gpu, local_hit_tokens=0, api_cached_tokens=0, computed_prefill_tokens=4112)
    assert verified_tier("off", 4096, off)


def test_scale_decision_boundaries(trial):
    from scale_report import decisions, verdict

    signs = {0: 1, 1: 1, 2: -1, "pooled": 1}
    assert verdict(signs) == "confirmed"
    assert verdict({k: -v for k, v in signs.items()}) == "reversed"
    assert verdict(dict(signs, pooled=0)) == "weakened"
    del signs[2]
    assert verdict(signs) == "untested"
    assert verdict(dict(signs, **{"extra": 1})) == "untested"
    pairs = [
        dict(test="admission-scaled", metric=m, repeat=i, baseline=1, candidate=0.75)
        for i in (0, 1, 2, "pooled")
        for m in ("attainment", "answers_s")
    ]
    result = list(decisions(pairs))
    assert [r["status"] for r in result] == ["untested", "untested", "reversed"]
    pairs[0]["candidate"] = None
    assert list(decisions(pairs))[-1]["status"] == "untested"
    with pytest.raises(ValueError, match="Duplicate"):
        list(decisions([*pairs, pairs[0]]))


def test_ramp_uses_all_original_payloads_and_counts_rejections(trial):
    from scale_report import L4_RAMP, offer, records, summaries

    source = {
        (int(r["repeat"]), int(r["seq"])): r
        for r in records(L4_RAMP / "requests.csv")
        if r["policy"] == "unbounded"
    }
    rows = []
    for rep in range(3):
        for req in trial.overload.workload(rep):
            ref = source[rep, req["seq"]]
            assert req["sha256"] == ref["sha256"] and req["arrival"] == float(ref["arrival"])
            job = dict(req, state="rejected", reason="token_budget")
            rows.append(
                offer(
                    "ramp",
                    "scaled",
                    rep,
                    "ramp",
                    req["kind"],
                    req["seq"],
                    None,
                    req["payload"],
                    req["input"],
                    348,
                    job=job,
                )
            )
    totals = [r for r in summaries(rows) if r["repeat"] == "pooled" and r["kind"] == "all"]
    (summary,) = totals
    assert summary["offers"] == summary["rejected"] == 108
    assert summary["seconds"] == 1044 and summary["wins"] == 0 and summary["usd_per_win"] is None
    assert summary["timely_output_tokens"] == 0 and summary["usd_per_1k_timely_output"] is None


def test_timely_output_excludes_late_and_refused_work_but_keeps_drain(trial):
    from scale_report import RATE, summaries

    rows = []
    for rep, seconds, size, state, won in (
        (0, 10, 10, "completed", True),
        (0, 10, 2048, "completed", False),
        (0, 10, 500, "rejected", False),
        (1, 15, 500, "completed", True),
    ):
        valid = state == "completed"
        rows.append(
            dict(
                workload="ramp",
                policy="scaled",
                repeat=rep,
                group="ramp",
                kind="routing" if size == 10 else "other",
                seconds=seconds,
                requested_output=size,
                state=state,
                valid=valid,
                wins=won,
                intervals=[],
                ttft_ms=100 if valid else None,
                completion_ms=1000 if valid else None,
            )
        )
    pooled = {r["kind"]: r for r in summaries(rows) if r["repeat"] == "pooled"}
    total = pooled["all"]
    assert total["wins"] == 2 and total["offers"] == 4
    assert total["timely_output_tokens"] == 510 and total["timely_output_tokens_s"] == 510 / 25
    assert total["usd_per_1k_timely_output"] == pytest.approx(25 * RATE / 3600 / 0.51)
    assert pooled["other"]["timely_output_tokens"] == 500
    assert pooled["other"]["seconds"] == 25


def test_scale_source_bundle_and_launcher_clock(trial, tmp_path, monkeypatch):
    import run_live

    archive = tmp_path / "bundle.tar.gz"
    run_live.archive_sources(archive, phase26=True)
    with tarfile.open(archive) as bundle:
        names = set(bundle.getnames())
        assert {
            "experiments/scale.json",
            "scripts/phase26-trial.sh",
            "benchmarks/scale_trial.py",
        } <= names
        assert not any(".lab" in name or ".." in name for name in names)
        bundle.extractall(tmp_path / "source", filter="data")
    subprocess.run(
        [sys.executable, "benchmarks/scale_trial.py", "--help"], cwd=tmp_path / "source", check=True
    )
    subprocess.run(["bash", "-n", "scripts/phase26-trial.sh"], check=True)
    seen = []

    def fake_aws(*args):
        if args[1] == "describe-instance-information":
            return {"InstanceInformationList": [{"PingStatus": "Online"}]}
        seen.extend(json.loads(args[args.index("--parameters") + 1])["commands"])
        return {"Command": {"CommandId": "fixture"}}

    monkeypatch.chdir(tmp_path / "source")
    monkeypatch.setattr(run_live, "aws", fake_aws)
    monkeypatch.setattr(run_live, "collect", lambda _: 0)
    monkeypatch.setattr(run_live.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(run_live.time, "time", lambda: 1000)
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_live", "worker", "bucket", "--phase26", "--started", "1970-01-01T00:16:40Z"],
    )
    assert run_live.main() == 0
    assert next(i for i, s in enumerate(seen) if "left=$((13420" in s) < next(
        i for i, s in enumerate(seen) if "gpu.lock timeout" in s
    )
    monkeypatch.setattr(run_live.time, "time", lambda: 13420)
    with pytest.raises(RuntimeError, match="window"):
        run_live.main()


def test_scale_plan_is_single_and_bounded(trial):
    import phase26_plan as plan

    host = dict(
        instance_type="g6e.2xlarge",
        instance_initiated_shutdown_behavior="terminate",
        associate_public_ip_address=True,
        root_block_device=[
            dict(volume_type="gp3", volume_size=220, encrypted=True, delete_on_termination=True)
        ],
    )
    changes = [
        dict(
            type=k,
            name=n,
            index="trial",
            mode="managed",
            change=dict(actions=["create"], after=host if k == "aws_instance" else {}),
        )
        for k, n in plan.EXPECTED
    ]
    example = dict(
        variables={
            k: dict(value=v)
            for k, v in dict(
                region="us-west-2",
                create_host=True,
                scale_trial=True,
                paired_trial=False,
                validation_trial=False,
            ).items()
        },
        resource_changes=changes,
    )
    assert "$9.09" in plan.estimate(example)
    host["root_block_device"][0]["encrypted"] = False
    with pytest.raises(ValueError, match="worker"):
        plan.estimate(example)
    host["root_block_device"][0]["encrypted"] = True
    changes[0]["change"]["actions"] = ["delete", "create"]
    with pytest.raises(ValueError, match="resource"):
        plan.estimate(example)


def test_reservations_hold_through_response_close(trial):
    from scale_report import audit_admission

    job = dict(
        seq=0, arrival=0, seen=0, dispatch=0, finish=3, input=4096, output=100, state="completed"
    )
    refused = dict(job, seq=1, arrival=2, seen=2, state="rejected", reason="token_budget", finish=2)
    next_job = dict(job, seq=2, arrival=3, seen=3, dispatch=3, finish=5)
    audit_admission([job, refused, next_job], 4200)
    with pytest.raises(ValueError, match="refusal"):
        audit_admission([job, dict(refused, state="completed")], 4200)
    with pytest.raises(ValueError, match="admission"):
        audit_admission([job, refused], None)


def test_unmeasured_host_cannot_support_ordering(trial):
    from scale_report import L4_CONTROL, comparison, decisions, records

    rows = []
    for rep in (0, 1, 2, "pooled"):
        for arm in trial.BUDGETS:
            for kind in ("incumbents", "arrivals"):
                rows.append(
                    dict(
                        workload="prefill",
                        policy=arm,
                        repeat=rep,
                        group="mixed",
                        kind=kind,
                        gap_p95_ms=100 if arm == "16384" else 50,
                        ttft_p95_ms=10,
                    )
                )
        for policy in trial.SPEC["policies"]:
            rows.append(
                dict(
                    workload="ramp",
                    policy=policy,
                    repeat=rep,
                    group="ramp",
                    kind="all",
                    attainment=0.5,
                    answers_s=0.1,
                )
            )
    assert len(records(L4_CONTROL)) == 24
    ratios = list(comparison(rows, [], trial.layout(4801)))
    assert [r["status"] for r in decisions(ratios)] == ["confirmed", "untested", "weakened"]
