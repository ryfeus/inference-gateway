# Phase 14 · Prefill and decode on two L4s

[Experiment contract](../plans/phase14-disaggregation.md) · [Trial client](../benchmarks/split_trial.py) · [Workload generator](../benchmarks/split_cases.py) · [Reducer](../benchmarks/split_report.py)

## CPU replay

Run from the repository root with Python 3.12 and uv. Rebuild the plot from the portable tables without credentials or GPUs.

```bash
mkdir -p .lab/plot14
cp results/2026-12-12-l4-disaggregation/runs.csv .lab/plot14/
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/split_figures.py .lab/plot14
```

With a private restore, set `RUN` to its directory name under `.lab/` and pass each run directory containing a scored cell exactly once. Use a fresh tracking directory to avoid counting a replay twice.

```bash
uv run --frozen python benchmarks/split_report.py .lab/tables14 ".lab/$RUN"
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/split_figures.py \
  .lab/tables14 --tracking .lab/tracking14
```

Each run directory contains the source tarball and two subdirectories, `trial` and `peer`, each with an invocation record and an `out/` tree. Keep all of these private. The reducer checks the file inventory, checksums, model and engine settings, paired inputs, token counts, clocks, success counts and transfer evidence. It requires all twelve distinct arm and repeat pairs. A retry must preserve the original order of remaining cells. Review the logs and retain the manifests from any failed attempts.

## Live procedure

Obtain fresh approval for the region, two instance types and time budget before running. The original authorization was specific to the December 12 experiment. Follow the [lab login and identity checks](live.md). Review the paired plan on an idle lab before provisioning. Use the same AWS profile and region throughout.

```bash
export AWS_REGION=us-west-2
scripts/lab plan-pair
scripts/lab provision-pair
make live-phase14
```

The plan adds two same-zone g6.2xlarge workers. The temporary security group allows TCP 1024–65535 only between group members for the model API, side channel and dynamic UCX connections. The model APIs bind to private addresses. Use only synthetic data in this isolated, trusted lab. Prefix reset requires vLLM development mode. Keep this mode out of the shared gateway.

Before launch, confirm both workers and both independent cutoffs. Each host requests shutdown after 225 minutes. Each EventBridge schedule targets its own instance at 239 minutes from its Terraform start time. The runner stops accepting work near the 207-minute mark to leave time for collection. Source and metadata are pinned for each invocation. A lock on each worker prevents concurrent clients. The peer advertises readiness for the named cell and waits for the client to finish before stopping its engine. A failure signals the other worker. Each host writes its own final SHA-256 manifest.

If the local session disconnects, set `RUN` to the same directory name and resume collection on both sides without restarting the benchmark.

```bash
python3 scripts/run_live.py --resume ".lab/$RUN"/trial
python3 scripts/run_live.py --resume ".lab/$RUN"/peer
```

When a trial process fails, inspect both logs, check remaining time and use `scripts/lab live-phase14` followed by the remaining cell names on the existing pair. The order is `split-0 balanced-0 tuned-0 fp8-0 balanced-1 tuned-1 fp8-1 split-1 tuned-2 fp8-2 split-2 balanced-2`. Never extend the original deadline. Restore and check both manifests and the source digest. Run `scripts/lab teardown` promptly even if collection fails. Verify both terminations, deletion of both volumes and absence of the temporary group and both schedules. Reusable storage, roles and the original outbound group remain.

## Reading the measurements

- **Complete replicas.** Round robin assigns alternating offers to two full servers. Tuned replicas prefer the smaller outstanding sum of prompt and requested output tokens, breaking ties toward the client host. They also use priority scheduling and a 512-token iteration budget. This compares bundles of changes. No single change gets credit for the full difference.
- **Split.** The first host sends one token back to the client with a KV lease. The client appends it to the prompt and asks the other host for the remaining tokens. The first-token time ends at producer delivery. The next gap includes decoder admission and transfer. The label control instead sends the original prompt and scores the decoder's independent first prediction. The producer prediction is retained for comparison.
- **Streams.** The interference window starts when all four streams have delivered at least 24 tokens and ends at the last arrival's first token. Count complete gaps crossing either edge. Compute percentiles from adjacent single-token events and report the largest delivery gap even for coalesced events. Give the quiet control a window of the same length as its cold burst. Check how many streams still run at the end.
- **Cache.** Reset both prefix caches before each group. Cold groups allow hits within the group. The primed burst seeds the 8,192 shared tokens on each prefill-capable worker with a separate suffix. The seeded ramp primes the first 75% of each shape. Seed work is outside the timed window. The decoder receives no separate seeds.
- **Mixed load.** Four waves of four offers start at 0, 8, 10 and 10.5 seconds with 2, 0.5, 0.125 and 2 seconds between offers. Chat and agent requests have 12 s to first token and 45 s to completion, documents 30/100 s and long outputs 45/170 s. Timing starts at scheduled release and includes queueing and client delay. Divide the output tokens in requests meeting both limits by wall time through the last completion. Class rates share this denominator. The compute estimate charges both hosts for that interval at the historical Oregon rate.
- **Evidence.** `runs.csv` has one row per group, `classes.csv` breaks down mixed and seeded groups, `offers.csv` pairs output hashes with the round-robin output and `acceptance.csv` scores both splits against the selected control. Transfer sums can overlap. GPU samples are one second apart and queue samples roughly half a second apart. Neither captures every short spike.
