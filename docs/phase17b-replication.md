# Phase 17B · Replaying prefix replication on two L4s

[Trial contract](../plans/phase17b-prefix-replication.md#frozen-trial) · [Predictions](../experiments/replication-freeze.json) · [Placement rules](../benchmarks/replication_cases.py) · [Driver](../benchmarks/replication_trial.py) · [Reducer](../benchmarks/replication_report.py)

## Reproduce the forecast on CPU

From the repository root use Python 3.12, the [private 27-request window](phase17a-residency.md#prepare-the-paired-inputs) and the tokenizer for `GEN_REV` in [models.env](../serving/models.env). The tokenizer and trace stay under the ignored `.lab/` directory. The reducer checks both digests. To fetch just the tokenizer if needed, run the first two commands. The remaining commands work offline with the trial dependencies installed.

```bash
source serving/models.env
curl -fsSL "https://huggingface.co/$GEN_MODEL/resolve/$GEN_REV/tokenizer.json" -o .lab/17a/tokenizer.json
mkdir -p .lab/17b
uv run --frozen --extra trial python benchmarks/replication_forecast.py \
  .lab/17a/tokenizer.json .lab/17a/replay.json .lab/17b/replay-forecast.json
cmp experiments/replication-freeze.json .lab/17b/replay-forecast.json
```

The freeze contains the ordered inputs' hashes, calibration hashes, service estimates, 84 batched forecasts and 144 independent [Phase 15 pilot](phase15-routing.md#reproduce-the-cpu-pilot) forecasts. The source snapshot carries this file to both hosts before scoring. The [Phase 12 simulation](phase12-simulation.md) supplies two generation workers with host spill disabled. The driver models one reusable prefix per offer. Unseen prefill sizes use interpolation on uncached length with a 45 ms zero-length intercept. The simulator assumes valid answers. The original validation stays separate.

## Run and collect

Obtain [approval for the run](live.md) and use the [paired live procedure](phase14-disaggregation.md#live-procedure). Verify the AWS identity, plan the pair and provision it once. For this trial invoke `make live-phase17b`. The lab uses one GPU lock per worker with a common deadline 207 minutes after provisioning. Each repeat rotates the ordered list `below at above public tight spare`. Each batched cell rotates the seven policies by the repeat index. Both replicas reset before each measured group. Setup and one warm-up per host precede measurement.

After a client interruption, set `RUN` to the original directory name under `.lab/` and collect the original invocations with these commands.

```bash
python3 scripts/run_live.py --resume ".lab/$RUN/trial"
python3 scripts/run_live.py --resume ".lab/$RUN/peer"
```

If a worker failed, retain both diagnostics and use `scripts/lab live-phase17b` with only the unfinished cell names on the same pair within budget. Verify the source snapshot and both manifests, release the workers promptly with `scripts/lab teardown` and confirm removal of both instances, disks, schedules, timer policies and the temporary pair security group. Retain the private archive. Keep invocation records, individual prompts and raw public replay outputs private.

## Restore the tables

Supply the original run directory and any separate completion directories as positional arguments after the destination. Run from the same source revision as the trial. The commands below use local evidence only.

```bash
uv run --frozen --extra trial python benchmarks/replication_report.py \
  --tokenizer .lab/17a/tokenizer.json --window .lab/17a/replay.json \
  .lab/17b/tables ".lab/$RUN"
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/replication_figure.py .lab/17b/tables
```

### Batched workload

The [Phase 5](../experiments/overload.json) class deadlines apply from scheduled release. The ramp offers 4, 8, 16 and 8 requests with 1,680, 640, 160 and 1,680 ms spacing. Each quartet has one unique 8K record, two visits to the current hot 4K record and one rotating 4K record. The hot owner changes at index 20. The labeled score requires the first token to decode to the correct access letter, the full requested output, and both deadlines. The three seeds rotate the class assigned to each position. Each repeat contains nine offers per class. Cache pressure describes the eight reusable records relative to the combined capacity. Transient prompts, suffixes and generated tokens also use blocks.

The separate public replay retains the [Phase 17A transformation](phase17a-residency.md#prepare-the-paired-inputs). Its hot group has a 6,144-token routing estimate. Other offers use at most 2,048 leading tokens in whole 512-token units, leaving at least one token to process. The first group uses routing deadlines and the rest use interactive deadlines. The score checks stream structure and deadlines. There is no semantic label. A full hit here covers the router's estimated prefix, which can be shorter than the engine's reusable region.

Round robin alternates replicas. Fewest counts outstanding calls. Least work sums positive residual estimates. Home uses the assigned owner. Cache first prefers a predicted hit, then the shorter residual. Predicted completion adds the new request's estimated service to residual work. Ties favor the owner. Each worker's whole-key LRU changes only on successful completion. The estimator sees neither measured hit counts nor future completions.

The copy policy uses predicted completion. At the second observation of a shared key, it also issues one request to the opposite worker if that worker lacks both a pending and a predicted resident copy. This pays for the prefix, a fresh 32-token suffix and one generated token. Negative sequence numbers identify this internal work. Ordinary requests can also populate both caches. The two workers never exchange KV. A later full hit on the copy target can have several causes, including another request.

### Tables and checks

- `groups.csv` gives per-repeat scores. The clock runs from scheduled time zero until every request and internal prefill finishes. Each logical offer counts once. Rates use this full duration. `imbalance` is the absolute difference in logical assignments divided by offers. Recovery backlog counts all earlier calls still unfinished at 14.4 s. Drain time measures how long those calls took to finish after that boundary. The placement comparison counts logical requests assigned to a different worker from predicted completion in the same repeat.
- `breakdown.csv` splits each policy by class and release stage. The denominators for rates remain the full policy durations. Pooled rows combine observations across repeats and sum durations. TTFT includes release delay and token gaps use successive observed token times. Prompt, cached and generated token totals give the class costs. Internal computed tokens are assigned to the class and stage that triggered each copy. Concurrent calls overlap, so summing service times overstates GPU time.
- `replicas.csv` compares per-worker usage, independent prompt sources, computed tokens, queue time, preemptions and actual cached-block removals. One-second device samples cover each policy's wall-clock window. The block observer counts successful hash removals before reset with no references held. A paired difference in evictions includes any change in subsequent routing.
- `schedules.csv` compares continuous iteration logs with prefill and decode totals, including each worker's 1,056-token warm-up. The prefill supplies the first output. Each remaining output costs a decode position. The reducer checks contiguous iteration numbers, batch limits, prefill totals and counter discrepancies. At a drained reset the logger can trail the counters by up to two iterations. Only the last group may lack decode positions, bounded by two batches of eight. The table retains the measured difference.
- `errors.csv` uses forecast minus observed, in percentage points of delivery, useful answers per second and milliseconds of p95 TTFT. `comparisons.csv` uses copy minus each baseline. A repeat needs strictly more wins and a higher rate against both. A workload needs at least two passing repeats.
- `controls/` holds the separate [serial intervention](phase15-routing.md#how-to-read-a-live-replay) with its measured delay, shifted order, spare capacity and guard. Each group has 256 scored requests plus a trigger. Read `feedback.csv` together with `sweeps.csv` to distinguish sustained loss from an initial stall. The control replica totals include served triggers. Sweep scores exclude them. Those single-request FIFO results cannot establish the same mechanism under batching.
