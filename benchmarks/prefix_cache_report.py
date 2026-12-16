"""Compare matched Phase 2 requests and retain counter evidence for cache attribution."""

import csv
import json
import os
import re
import statistics
import sys
from pathlib import Path

from report import summarize, track

CFG = json.loads(Path("experiments/prefix-cache.json").read_text())
MODES = ("off", "native", "lmcache")
BASELINE = Path("results/2026-12-09-l4/summary.csv")


def total(text, name, **labels):
    values = []
    for line in text.splitlines():
        if not (line.startswith(name + "{") or line.startswith(name + " ")):
            continue
        key, value = line.rsplit(" ", 1)
        if all(f'{k}="{v}"' in key for k, v in labels.items()):
            values.append(float(value))
    return sum(values) if values else None


def stage_metrics(before, after, rows):
    def delta(name, **labels):
        first = total(before, name, **labels)
        last = total(after, name, **labels)
        if first is not None and last is not None and last >= first:
            return last - first
        return None

    def window_mean(name, scale=1):
        count = delta(name + "_count")
        value = delta(name + "_sum")
        return scale * value / count if count and value is not None else None

    hits = [r["usage"].get("prompt_tokens_details") or {} for r in rows]
    return {
        "requests": len(rows),
        "prompt_tokens": sum(r["usage"]["prompt_tokens"] for r in rows),
        "output_tokens": sum(r["usage"]["completion_tokens"] for r in rows),
        "api_cached_tokens": sum(d["cached_tokens"] for d in hits)
        if all(d.get("cached_tokens") is not None for d in hits)
        else None,
        "local_hit_tokens": delta("vllm:prefix_cache_hits_total"),
        "external_hit_tokens": delta("vllm:external_prefix_cache_hits_total"),
        "computed_prefill_tokens": delta("vllm:request_prefill_kv_computed_tokens_sum"),
        "preemptions": delta("vllm:num_preemptions_total"),
        "lookup_ms_mean": window_mean("vllm:lmcache_mp_lookup_duration_seconds", 1000),
        "prefill_ms_mean": window_mean("vllm:request_prefill_time_seconds", 1000),
        "host_tier_hit_tokens": delta("lmcache_mp_lookup_hit_l1_tokens_total"),
        "host_load_gbps_mean": window_mean("lmcache_mp_l0_l1_load_throughput_GB_per_second"),
        "host_chunks_loaded": delta("lmcache_mp_num_chunks_loaded_total"),
        "host_evicted_chunks": delta("lmcache_mp_l1_evicted_chunks_total"),
        "host_used_bytes_after": total(after, "lmcache_mp_l1_memory_usage_bytes"),
        "host_dma_seconds": delta(
            "lmcache_mp_transfer_phase_elapsed_seconds_total", phase="staging", direction="h2d"
        ),
        "ttft_ms_median": statistics.median(r["ttft_ms"] for r in rows),
    }


def kv_bytes(config):
    return 2 * config["num_hidden_layers"] * config["num_key_value_heads"] * config["head_dim"] * 2


def attributed(group):
    local = group["local_hit_tokens"]
    external = group["external_hit_tokens"]
    computed = group["computed_prefill_tokens"]
    expected = group["requests"] * group["prefix_tokens"]
    mode, stage = group["mode"], group["stage"]
    if mode == "off" or stage == "prime" or (mode == "native" and stage == "probe"):
        return (
            local == 0
            and external == 0
            and computed is not None
            and computed >= group["prompt_tokens"]
        )
    if mode == "lmcache" and stage == "probe":
        return local == 0 and external == expected and computed == group["prompt_tokens"] - expected
    return local == expected and external == 0 and computed == group["prompt_tokens"] - expected


def write_csv(path, rows):
    if rows:
        with path.open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def comparisons(out):
    rows = []
    for file in sorted(out.glob("*/*/group.json")):
        group = json.loads(file.read_text())
        key = file.parent.name
        off = out / "off" / key
        if not (off / "group.json").is_file():
            continue
        control = json.loads((off / "group.json").read_text())
        candidate = json.loads((file.parent / "requests.json").read_text())
        reference = json.loads((off / "requests.json").read_text())
        if [r["input_sha256"] for r in candidate] != [r["input_sha256"] for r in reference]:
            raise ValueError(f"Unmatched prompts: {key}")

        def output(row):
            return [t for e in row["events"] for t in e["ids"]]

        group.update(
            stage_metrics(
                (file.parent / "before.prom").read_text(),
                (file.parent / "after.prom").read_text(),
                candidate,
            )
        )
        group["matching_outputs"] = sum(
            output(c) == output(r) for c, r in zip(candidate, reference, strict=True)
        )
        group["tier_verified"] = attributed(group) and attributed(control)
        group["ttft_speedup_vs_off"] = (
            control["ttft_ms_median"] / group["ttft_ms_median"] if group["tier_verified"] else None
        )
        group["output_tps"] = group["output_tokens"] / group["elapsed_s"]
        rows.append(group)
    return rows


def calibration(out):
    with BASELINE.open() as file:
        historical = list(csv.DictReader(file))
    rows = []
    for file in sorted(out.glob("calibration-*/group.json")):
        observed = summarize(file.parent)
        history = [
            r
            for r in historical
            if r["workload"] == "fixed"
            and r["concurrency"] == "1"
            and int(r["prompt_words"]) == observed["prompt_words"]
        ]
        for metric in ("ttft_ms_p95", "output_tps"):
            base = statistics.median(float(r[metric]) for r in history)
            value = observed[metric]
            rows.append(
                dict(
                    prompt_words=observed["prompt_words"],
                    metric=metric,
                    historical_median=base,
                    replay=value,
                    change_pct=100 * (value / base - 1),
                )
            )
    return rows


def plot_ttft(out, groups):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    figure, axis = plt.subplots(figsize=(7.6, 4.1), layout="constrained")
    sizes = CFG["prefix_tokens"]
    for mode, stage, label, color, marker in [
        ("off", "probe", "Full recomputation", "#4b5563", "s"),
        ("lmcache", "probe", "LMCache host restore", "#a6470b", "D"),
        ("native", "resident-c1", "Native GPU hit", "#146477", "o"),
    ]:
        medians = []
        for size in sizes:
            values = [
                g["ttft_ms_median"]
                for g in groups
                if g["mode"] == mode
                and g["stage"] == stage
                and g["prefix_tokens"] == size
                and g["tier_verified"]
            ]
            medians.append(statistics.median(values) if len(values) == CFG["repeats"] else None)
        axis.plot(range(len(sizes)), medians, label=label, color=color, marker=marker, linewidth=2)
    axis.set_xticks(range(len(sizes)), [f"{size:,}" for size in sizes])
    axis.set_xlabel("Shared prefix (tokens)")
    axis.set_ylabel("Median time to first token (ms, log scale)")
    axis.set_yscale("log")
    axis.set_yticks([50, 100, 250, 500, 1000, 2500, 5000, 10000])
    axis.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"{y:,.0f}"))
    axis.grid(axis="y", alpha=0.23)
    axis.spines[["top", "right"]].set_visible(False)
    axis.legend(frameon=False)
    figure.savefig(out / "prefix-cache-ttft.png", dpi=160)
    plt.close(figure)


def render(out):
    groups = comparisons(out)
    write_csv(out / "prefix-cache.csv", groups)
    if groups:
        plot_ttft(out, groups)
    controls = calibration(out)
    write_csv(out / "calibration.csv", controls)
    expected = (
        len(MODES)
        * len(CFG["prefix_tokens"])
        * CFG["repeats"]
        * (2 + len(CFG["resident_concurrency"]))
    )
    verified = sum(g["tier_verified"] for g in groups)
    model = json.loads((out / "model-config.json").read_text())
    token_bytes = kv_bytes(model)
    lines = [
        "# Phase 2 prefix caching",
        "",
        f"{verified} of {expected} expected measurement groups passed tier attribution.",
        "",
        "The table gives median client TTFT across three single-request repeats. "
        "Cells require complete counter-verified repeats. The off column replays the same "
        "request as its native and LMCache columns in each condition.",
        "",
        "| Prefix | Off, warm (ms) | Native GPU (ms) | LMCache GPU (ms) | "
        "Off, probe (ms) | Native after reset (ms) | LMCache after reset (ms) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for length in CFG["prefix_tokens"]:
        cells = []
        for stage in ("resident-c1", "probe"):
            for mode in MODES:
                data = [
                    g["ttft_ms_median"]
                    for g in groups
                    if g["mode"] == mode
                    and g["prefix_tokens"] == length
                    and g["stage"] == stage
                    and g["tier_verified"]
                ]
                cells.append(
                    f"{statistics.median(data):.1f}" if len(data) == CFG["repeats"] else "—"
                )
        lines.append("| " + " | ".join([str(length), *cells]) + " |")
    lines += [
        "",
        f"The model needs {token_bytes:,} BF16 KV bytes/token. "
        "The 32,768-token shared prefix occupies "
        f"{32768 * token_bytes / 2**30:.2f} GiB before allocator overhead.",
        "",
    ]
    for length in CFG["prefix_tokens"]:
        probes = [
            g["ttft_speedup_vs_off"]
            for g in groups
            if g["mode"] == "lmcache"
            and g["prefix_tokens"] == length
            and g["stage"] == "probe"
            and g["tier_verified"]
        ]
        if len(probes) == CFG["repeats"]:
            wins = sum(value > 1 for value in probes)
            lines.append(
                f"- At {length:,} tokens, host restoration beat matched recomputation "
                f"in {wins}/{len(probes)} repeats. Median paired TTFT speedup was "
                f"{statistics.median(probes):.2f}×."
            )
    lines.append("")
    for mode in MODES:
        log = out / f"{mode}-engine.log"
        if log.exists():
            capacity = re.search(r"GPU KV cache size: ([\d,]+) tokens", log.read_text())
            available = re.search(r"Available KV cache memory: ([\d.]+) GiB", log.read_text())
            if capacity:
                n = int(capacity[1].replace(",", ""))
                budget = available[1] + " GiB" if available else "unavailable"
                lines.append(
                    f"- {mode} reported {n:,} KV slots ({n * token_bytes / 2**30:.2f} GiB "
                    f"of theoretical payload). The engine memory budget was {budget}."
                )
    matched = sum(g["matching_outputs"] for g in groups if g["mode"] != "off")
    compared = sum(g["requests"] for g in groups if g["mode"] != "off")
    lines += [
        "",
        f"{matched}/{compared} cached-mode requests produced the same generated token IDs "
        "as their cache-off controls. See prefix-cache.csv for each request group's "
        "cache attribution, throughput, preemptions, computed tokens and paired speedup.",
        "",
        "The GPU reset is deliberate. A native probe measures recomputation, and an "
        "LMCache probe measures restoration from host RAM. An idle occupancy gauge does "
        "not measure reusable GPU blocks. The concurrent batch tests shared resident "
        "prefixes at four clients. The saturation point requires a separate sweep.",
    ]
    (out / "prefix-cache.md").write_text("\n".join(lines) + "\n")
    for mode in MODES:
        valid = [g for g in groups if g["mode"] == mode and g["tier_verified"]]
        if valid:
            track(
                out,
                "prefix-cache-" + mode,
                {"verified_groups": len(valid)},
                {"mode": mode, "model_revision": os.environ["GEN_REV"]},
            )
    return verified == expected and len(controls) == 4


if __name__ == "__main__":
    sys.exit(0 if render(Path(sys.argv[1])) else 1)
