import importlib.util
from pathlib import Path


def report():
    file = Path(__file__).resolve().parents[2] / "benchmarks/report.py"
    spec = importlib.util.spec_from_file_location("trial_report", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_native_histogram_uses_window_delta(tmp_path):
    for phase, count, total in [("before", 10, 9), ("after", 12, 10)]:
        (tmp_path / f"metrics-{phase}.prom").write_text(
            f'vllm:example_count{{model_name="qwen"}} {count}\n'
            f'vllm:example_sum{{model_name="qwen"}} {total}\n'
        )
    assert report().histogram(tmp_path, "example") == 500
    assert report().histogram(tmp_path, "absent") is None


def test_paired_overhead_excludes_warmups_and_unmatched_trials():
    rows = [
        {"ok": True, "warmup": pair < 0, "pair": pair, "route": route, "latency_ms": latency}
        for pair, route, latency in [
            (-1, "direct", 0),
            (-1, "gateway", 100),
            (0, "direct", 10),
            (0, "gateway", 12),
            (1, "gateway", 28),
            (1, "direct", 30),
            (2, "direct", 500),
        ]
    ]
    results = report().pairs(rows)
    assert results["pairs"] == 2
    assert results["paired_delta_latency_ms_median"] == 0
