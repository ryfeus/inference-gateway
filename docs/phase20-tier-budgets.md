# Phase 20 · Measure prefill budgets on two L4s

[Measured results](../results/2026-12-13-l4-tier-budgets/report.md) · [Archive hashes and cleanup](../results/2026-12-13-l4-tier-budgets/provenance.json)

[Registered design](../plans/phase20-tier-budgets.md#frozen-trial) · [Inputs and placement](../benchmarks/tier_cases.py) · [Live client](../benchmarks/tier_trial.py) · [Local tests](../tests/unit/test_tier_budgets.py)

## Local checks

Run `make check` and `make verify` at the repository root. For the targeted tests run `uv run --frozen python -m pytest tests/unit/test_tier_budgets.py`. They exercise the private client against mock streams, including concurrent dispatch, duplicate closure, incomplete output, failure and cancellation. The ordinary gateway has no tier-routing changes.

## Authorized live replay

Use the [per-run approval protocol](live.md) and [paired live procedure](phase14-disaggregation.md#live-procedure). Verify the caller and review `scripts/lab plan-pair` before creating the pair. After `scripts/lab provision-pair`, verify both termination schedules, then use `make live-phase20`. Keep the invocation directories private. Each repeat cycles through four engine configurations. Budgets are tokens per scheduling iteration on the client host and peer.

| Configuration | Scheduler | Budgets | Client policies |
|---|---|---|---|
| equal | FCFS | 2,048 / 2,048 | shared, dedicated, adaptive |
| ranked | native priority | 2,048 / 2,048 | priority |
| tiered | FCFS | 512 / 4,096 | shared, dedicated, adaptive |
| ranktier | native priority | 512 / 4,096 | priority |

Within an engine configuration, drain all requests and reset both prefix caches between traces. Warm-up and final probes each submit one 128-token prompt with four output tokens per host. Only the scheduled traces count toward service rates. Collect both manifests, source, metrics and iteration logs. For a local interruption, set `RUN` to the original run directory name under `.lab/` and resume collection for both roles.

```bash
python3 scripts/run_live.py --resume ".lab/$RUN/trial"
python3 scripts/run_live.py --resume ".lab/$RUN/peer"
```

If a remote command failed, preserve the failed archive. On the same approved pair within the original time limit, use `scripts/lab live-phase20` with only the missing configuration names and repeat suffixes. Verify the archives and remove temporary resources with `scripts/lab teardown` promptly. Confirm both terminations, both root volumes gone and no trial security group, timer policies or schedules remaining. Preserve reusable infrastructure and the private archive.

## Reduce the verified pair

From the repository root use the original source revision with the restored pair. The reducer accepts additional run directories after the first if needed. It rejects repeated complete configurations and requires the entire matrix. No AWS access or model download is needed.

```bash
uv run --frozen python benchmarks/tier_report.py .lab/20/tables ".lab/$RUN"
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/tier_figure.py .lab/20/tables
```

- `requests.csv` contains one row per logical offer. Latency, first token and token two include client delay from scheduled arrival. The first gap is token two minus token one. A first token over 30 seconds counts as starvation even if its class allows more time.
- `groups.csv` contains one complete replay per row. The stall window begins at 1.5 seconds and ends at the latest first token across both the initial batch burst and the first latency wave. Include the entire gap crossing either edge. Exclude the second latency wave from this window. Interpret p95 alongside the worst interval and the number of streams still active at window end. Counts above 100, 200 and 800 ms are post-run diagnostics. They do not enter the decision rule.
- `delivery.csv` gives class and composite statistics. Filter by one scope to avoid double counting. Batch combines background and offline. New includes everyone except the four initial interactive streams. A pooled percentile uses individual observations from all three repeats. Rates divide by total time to drain. They exclude setup and probes.
- `comparisons.csv` gives split minus equal for matched repeats. The changed count records offers assigned to a different host. Check all five conditions in the [decision rule](../plans/phase20-tier-budgets.md#decision-rule-and-audit) within each repeat before counting wins.
- `workers.csv` reconciles per-host work, queue time, iteration sizes and idle time. A worker is idle here when it has no open client request. The separate device samples measure utilization at one-second resolution. They use synchronized wall clocks only for attribution. Request times use the single client clock.
- `schedules.csv` counts logged context and decode positions including probes. The first output is produced by prefill. For each measured group the expected decode count is output tokens minus completed requests. Check these sums before allowing up to two omitted positions in the final probe only.
- `startup.csv` gives seconds from engine launch to ready and from the previous configuration’s completion marker to ready on each host. The latter includes wrapper and synchronization overhead after that marker. No in-place budget switch is assumed.
