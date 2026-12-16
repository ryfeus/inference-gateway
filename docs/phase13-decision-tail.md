# Replaying the decision latency investigation

[Results](../results/2026-12-11-l4-decision-tail/report.md) · [Frozen experiment](../plans/phase13-decision-tail.md) · [Original simulation](phase12-simulation.md)

## Portable replay

Use Python 3.12 from the repository root. The committed controls and observations are sufficient for the comparison. The reducer also checks the earlier Phase 12 p95 values against the Phase 8.6 offers.

```bash
src=results/2026-12-11-l4-decision-tail
dest=.lab/tail-replay
uv run --frozen python benchmarks/tail_report.py "$dest" --portable "$src"
for table in historical historical-pairs runs batches admission pooled comparisons validation pairs; do
  cmp "$src/$table.csv" "$dest/$table.csv" || exit 1
done
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/tail_figures.py \
  "$dest" --tracking .lab/tail-tracking
```

Use a fresh tracking directory or omit `--tracking` to draw the figure alone. Each of the 24 local MLflow runs includes the live outcomes and six simulations of the same trial. The second replay uses the committed timing table at seven decimal places in milliseconds. The table omits model inputs, outputs and infrastructure identifiers.

## Repeating the GPU measurement

Obtain separate approval for a new experiment. Follow the [live procedure](live.md) on one Oregon g6.2xlarge. Use `make live-phase13` instead of `make live`. This builds the pinned Decider image and runs the scheduler in process. It writes private logs, device samples, full probabilities, batch membership and the worker manifest under the run directory. If collection is interrupted, resume the same invocation with `python3 scripts/run_live.py --resume .lab/<run>`. Verify the archive, tear down the lab worker with `scripts/lab teardown` and check instance termination, volume deletion and removal of the cutoff schedule. Reduction can continue offline.

```bash
uv run --frozen python benchmarks/tail_report.py .lab/tail-tables --archive ".lab/<run>/out"
```

Replace `<run>` with the recorded directory name. The raw path validates every manifest entry, fixture digest, backend namespace, model revision, reference answer, offer, admission, dispatch and drain. The portable path verifies the observation and fixture hashes and the identity and release time of every offer. Only the raw path can validate the original probability vectors and worker clocks.

## What the model knows

The [workload](../benchmarks/tail_cases.py) preserves all 96 scheduled questions in each ramp. It moves only the 4,096-token registration at 6,100 ms. Both schedules shifted by 15 ms are held out. The simultaneous and omitted cases are controls. The four conditions rotate across repeats and workload order alternates. Each trial starts with freshly registered states. The dispatch clock begins after that fill. Elapsed time includes every subsequent cold encode and final drain. The tables also show goodput including initial fill.

The [prediction steps](../benchmarks/tail_model.py) are cumulative.

1. `phase12` reuses the original service curves, state length proxies, width cap of four and stable input order at ties.
2. `priority_match` requires matching priority and allows the scheduler's 16-request cap.
3. `length_match` replaces the proxy with the actual rendered token count for each state.
4. `dispatch_cutoff` expires queued requests one calibrated query duration before their caller deadline. Already active work still consumes service time.
5. `calibrated` is the primary prediction. It adds median isolated 1K, 2K and 4K registration costs and 1K and 2K query costs at widths one through four. Each probe has three repeats before the agent ramps. Linear interpolation uses the closest endpoint outside the sampled range. The same Phase 9C correctness mask applies throughout.
6. `observed_order` uses measured admission times, or release plus measured lag for rejected offers. It resubmits every offer and does not force outcomes or service durations. This diagnostic uses information unavailable when scheduling future load.

For each ramp the p95 is the observation at rank `ceil(0.95 × completed)` in ascending latency order. It includes incorrect completed answers. A separate comparison recomputes both p95s on the intersection of logical offers completed by both systems. Rejected, expired, withdrawn and timed-out questions remain in the denominator of correct on-time attainment. Grouped rows pool answers and seconds before calculating rates and percentiles. Validation uses one observation per ramp, with equal weight on all 12 early and late trials. Only the declared calibrated model determines the primary result.

## Additional diagnostics

`batches.csv` applies both cost models to each measured dispatch exactly once, holding the actual width and rendered length fixed. The comparison includes abandoned rows and uses the enclosing dispatch interval if all clients left. The cold cost includes registration service only. The query probes end at width four.

`admission.csv` is an exploratory test added after inspecting the late handoff outcomes. Starting from the recorded-time replay, exchange only the arrival timestamps of the tool and escalation requests scheduled at 6,360 ms. The recorded time for a rejected offer is its call start. The number pending immediately before those calls excludes work already dispatched or returned. The swap has no role in choosing or scoring a prediction.

The original predictor used the original caller deadline when labeling a queued withdrawal. A subsequent edge-case fix labels a pending cutoff that precedes withdrawal as expired. All nine derived tables matched byte for byte with both versions. All scheduled withdrawals in this experiment precede the cutoff.
