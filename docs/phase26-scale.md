# Phase 26 · Single L40S scale check

[Measured results](../results/2026-12-15-l40s-scale/report.md) · [Evidence and teardown](../results/2026-12-15-l40s-scale/provenance.json) · [Registered design](../plans/phase26-scale.md) · [Pinned inputs](../experiments/scale.json) · [Trial driver](../benchmarks/scale_trial.py) · [Offline analysis](../benchmarks/scale_report.py)

## What this checks

Use the same synthetic workloads as the [L4 prefill](../results/2026-12-09-l4-prefill/report.md), [L4 prefix](../results/2026-12-09-l4-prefix-cache/report.md) and [L4 admission](../results/2026-12-10-l4-overload/report.md) experiments. The GPU, architecture, weight precision and available cache change together. Compare the direction of each policy effect within a machine. A ratio across machines cannot isolate any one of those changes.

The [Qwen checkpoint](https://huggingface.co/Qwen/Qwen3-30B-A3B-Instruct-2507-FP8/tree/5a5a776300a41aaa681dd7ff0106608ef2bc90db) has four FP8 shards totaling 31,175,618,584 bytes. Its tokenizer digest matches the earlier 4B trials. The worker checks all four shards, the tokenizer and the model configuration before serving. The measured scheduler capacity determines the common lengths and scaled admission budget. A missing transfer counter leaves the corresponding cache comparison untested.

## Offline checks

Use `make check` and `make verify`. These checks use local fixtures and never start a worker. The fixtures exercise block rounding, insufficient capacity, effective configuration, cache attribution, original prompt digests, closed reservations, missing comparisons, reversals, plan scope and the remote clock guard.

The [L4 prefill table](../experiments/phase26-l4-prefill.csv) contains three repeat p95 values and a separately computed pooled p95 for each metric and policy. Its source was the 511-file Phase 3 archive with manifest SHA-256 `4a3131cd71d9345e255bfcb1509f34c6620e2aae0ec9b561d7b239e559ec5343`. To rebuild it, set `L4_OUT` to the verified historical output directory and run from the repository root with cached dependencies.

```bash
PYTHONPATH=benchmarks uv run --offline --frozen python - "$L4_OUT" <<'PY'
from pathlib import Path
import sys
from scale_report import historical_prefill
historical_prefill(Path(sys.argv[1]), Path(".lab/26/reference.csv"))
PY
cmp experiments/phase26-l4-prefill.csv .lab/26/reference.csv
```

The historical cache reference pairs native resident-c1 with the LMCache and cache-off post-reset probe stages from [Phase 2](../results/2026-12-09-l4-prefix-cache/prefix-cache.csv). Those stages use different suffix indices. The new comparison uses suffix 1 in all three modes. Treat the historical ratios as context. For admission use total timely offers divided by total offers or summed elapsed seconds from the [original repeats](../results/2026-12-10-l4-overload/repeats.csv). The original and scaled columns share the historical 49,152-token control.

## Authorized live run

Follow the [paid trial protocol](live.md). Verify your selected AWS profile and account. Confirm the Oregon offering, quota, rate and private storage. Keep all invocation paths, Terraform plans, identifiers and logs under the ignored `.lab/` tree.

1. Run `scripts/lab plan-scale`. Inspect the saved plan for exactly one Oregon `g6e.2xlarge`, encrypted 220 GiB gp3 with deletion on termination, one clock, one policy and one termination schedule. Obtain the required estimate and teardown approval before applying. The four-hour estimate includes one public IPv4 address and excludes private archive charges.
2. Run `scripts/lab provision-scale` to apply only that plan. Check the original clock, instance type, attached disk, termination on shutdown, scoped IAM policy and enabled single-target termination at minute 239. The boot shutdown is set for 225 minutes. A failed apply needs a state check before any further action. Preserve the original clock.
3. Run `make live-phase26` on that worker. The SSM runner verifies a source snapshot and acquires the single GPU lock. The work timeout uses minute 207 of the Terraform clock and deducts SSM delivery delay. The worker checks actual GPU identity and disk space before downloading weights. A lost local connection can be recovered with `python3 scripts/run_live.py --resume "$RUN"` against the existing local invocation directory. Never submit a second job to recover a collection disconnect.
4. Verify the source digest, host manifest, counts and all archived copies. Recheck identity, inspect removal scope and run `scripts/lab teardown`. Confirm EC2 termination and the absence of the root volume, timer, temporary policy and scoped Terraform resources. Keep the private archive. Record actual wall time separately from the scored group clocks.

## Replay after collection

With the verified invocation directory in `RUN`, keep `source.tar.gz` and `out/` together. Choose an empty destination and a new local tracking directory. Omit `--tracking` to compare output files without adding tracking runs.

```bash
MLFLOW_DISABLE_TELEMETRY=true MPLBACKEND=Agg uv run --offline --frozen --extra trial \
  python benchmarks/scale_report.py "$RUN" --dest .lab/26/replay --tracking .lab/26/tracking
```

- `offers.csv` retains one row per request, including prime work and every refusal. Use the input and output hashes to check pairings. Compare the cache return stage separately from its prime. Warm-ups, cache seed traffic, and terminal telemetry probes are excluded from scored groups.
- `groups.csv` retains counter deltas, computed input, engine queue time, transfer chunks, preemptions and time through drain. Host bytes are inferred from observed chunks, chunk size and the BF16 layout. The host tier requires both the external hit and the actual load count.
- `summary.csv` separates individual repeats and pooled distributions. Classes share the full group clock. Their dedicated compute costs overlap. Incumbent gaps use only adjacent single-token events intersecting the prefill window. Quiet controls use the same window duration. The 12/45-second limits on prefill and cache groups are retrospective. Admission uses the [original per-class deadlines](../experiments/overload.json) from scheduled arrival.
- For the additional token comparison, sum the verified output lengths of requests meeting both deadlines. Divide that sum by the same elapsed seconds as the answer rate. Instance dollars per 1,000 timely output tokens use the same instance charge as dollars per timely answer. Late work consumes time and contributes zero timely tokens. The [registered verdicts](../results/2026-12-15-l40s-scale/decisions.csv) use the original endpoints.
- `ratios.csv` and `scale.png` compare candidate to control. Lower ratios favor shorter waits and higher ratios favor better delivery. `decisions.csv` requires three paired repeats and a pooled measurement. Positive signs favor the registered direction, negative signs reverse it, zero denotes ties or mixed endpoints and blanks indicate missing evidence. Preserve an untested decision for incomplete evidence.

For the December 15 run, compare `offers.csv`, `groups.csv`, `summary.csv`, `ratios.csv`, `decisions.csv` and `scale.png` with the [published files](../results/2026-12-15-l40s-scale/). A complete replay has 540 requests including 36 primes, 108 groups and 36 pooled MLflow runs with tracking enabled.
