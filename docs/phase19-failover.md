# Phase 19 · Replay-safe failover on two L4s

[Measured results](../results/2026-12-13-l4-failover/report.md) · [Source hashes and teardown](../results/2026-12-13-l4-failover/provenance.json)

[Experiment and decision rule](../plans/phase19-failover.md#frozen-trial) · [CPU tests](../tests/unit/test_failover.py) · [Arrivals](../benchmarks/failover_cases.py) · [Isolated driver](../benchmarks/failover_trial.py) · [Archive audit](../benchmarks/failover_report.py)

## Before provisioning

Run `make check` and `make verify` from the repository root. The targeted command is `uv run --frozen python -m pytest tests/unit/test_failover.py tests/unit/test_main.py`. These tests exercise local policies, HTTP streams and the existing gateway contract without provider credentials. They cannot validate a live serving engine.

The trial uses a private client and two independent copies of the pinned generation model. Only the synthetic labeled target can change destination. No state handles, decisions or ordinary gateway POSTs participate. Each target owns a single absolute deadline. The first local attempt must certify that no generation reached the backend and no response reached the caller. A remote 429 or 503 alone is insufficient. The driver propagates task cancellation while waiting, acquiring the FIFO and consuming the stream. A committed stream failure ends delivery. Every submitted call is charged, including work that produced no visible answer.

| Fault | First boundary | Eligible action |
|---|---|---|
| Healthy | Normal FIFO admission | Original primary submission |
| Saturation | Full measured primary FIFO | Reject with 429, retry the primary once after backoff, or use the other origin |
| 429 or 503 | Injected refusal before model submission | Preserve original status on rejection. For same-origin retry wait one second plus seeded jitter. |
| Slow | Completed primary output held before caller headers | Return 504 at the deadline and count discarded work |
| Termination | Primary serving container confirmed exited and health GET refused | Return 502, probe once more with jitter, or use the available host |

For the slow case an adapter withholds the completed response. The GPU may already be free before the synthetic timeout. The termination condition stops the serving process after a drain, leaving the EC2 worker available to run the client. Losing a connection in the middle of a generation is covered by the CPU safety tests. There is no live retry after such a loss.

## Paired live procedure

Follow the [per-run approvals](live.md) and [two-worker procedure](phase14-disaggregation.md#live-procedure) for identity verification, `scripts/lab plan-pair`, provisioning and cleanup. Once the approved pair is ready, use `make live-phase19`. Use no other live trial on the pair.

The six cells run in order `short-0 long-0 long-1 short-1 short-2 long-2`. Each short cell has 80 groups. Each long cell adds four terminated-primary groups after the main 80. The same client host runs an independent CPU-only container for the stopped-primary condition. The remote command preserves per-cell logs and uploads checksums on exit. The workload deadline is fixed relative to the original provisioning time.

After a local interruption, set `RUN` to the directory name under `.lab/` and resume collection of each original command.

```bash
python3 scripts/run_live.py --resume ".lab/$RUN/trial"
python3 scripts/run_live.py --resume ".lab/$RUN/peer"
```

Retain both archives on failure. If a worker stopped before completing a cell, pass only the incomplete cell names to `scripts/lab live-phase19` on the same authorized pair within budget. Validate both source records and file inventories. Use `scripts/lab teardown` promptly after verification. Confirm both terminations and removal of root volumes, both schedules, temporary timer policies and the dedicated security group. Keep all private invocation records in `.lab/`.

## Rebuild the tables

Use the matching Qwen tokenizer from [the Phase 17B setup](phase17b-replication.md#reproduce-the-forecast-on-cpu). The trial uses synthetic prompts only. No public trace is needed. The example assumes the tokenizer already exists locally and the original paired archive has been restored. Append additional completion directories if needed.

```bash
uv run --frozen --extra trial python benchmarks/failover_report.py \
  --tokenizer .lab/17a/tokenizer.json .lab/19/tables ".lab/$RUN"
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/failover_figure.py .lab/19/tables
```

- `groups.csv` measures one complete policy replay per row. Primary depth and fallback load count ongoing and queued blockers. The target route and submission delays start at its scheduled release. Remaining first-token time is signed at model submission. Target latency measures time to the final outcome, including refusal or timeout. The two `_vs_healthy` columns compare first-token and completion latency only for matched successful responses. Existing traffic includes fallback blockers and both unrelated sweeps.
- `delivery.csv` splits results by role and deadline class. A rate always uses the entire group duration through drain. Pooled rows sum durations, combine observations and compute percentiles from individual token times. Abandoned work contributes resource costs and no timely delivery.
- `workers.csv` records per-host sources, priming, block turnover and client queue delays. The burst clears when the initial blockers and any target assigned to that host finish upstream. Final drain is measured from the last scheduled release among served jobs. The separate engine queue counter excludes time waiting in the driver.
- `comparisons.csv` gives fallback minus each control within repeat. A passing repeat requires a timely target gain, a strictly higher total useful rate and no loss of timely existing fallback answers against both controls. A configuration needs at least two passing repeats.
- `timeline.csv` follows each unrelated arrival across both sweeps by prefix size, fallback load and policy. Each row pools 18 observations across three admission faults, two primary depths and three repeats.
- `schedules.csv` checks every logged serial iteration against per-request computed input and decode work, including warm-up and priming. Only the final two positions may be absent after the last request starts. An unexplained difference or duplicate model submission fails the audit.
