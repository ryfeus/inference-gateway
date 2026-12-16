# Reproducing Phase 12

[Simulation contract](../plans/phase12-fleet.md) · [Results and validation](../results/2026-12-11-simulated-fleet/report.md) · [Scenario settings](../experiments/fleet.json)

Run from the repository root on Python 3.12. The paired sweep, validation and ordinary tests use local CPU time and committed inputs. No AWS session, model weights, provider calls or live workers are required.

```bash
uv run --frozen python benchmarks/fleet_report.py .lab/fleet/tables \
  --archive .lab/fleet/outcomes.jsonl.gz
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/fleet_figures.py \
  .lab/fleet/tables --tracking .lab/fleet/tracking
```

Use a fresh tracking directory. Omit `--tracking` for just the figure. Each MLflow run represents three paired scenario repeats, including their minimum and maximum goodput and attainment. The compressed archive contains every offer and outcome keyed by run and request. Times are milliseconds. Null deadline or withdrawal means no such limit. Worker indices are local simulation indices.

## Check the replay

The published run used an earlier version of [fleet_sim.py](../benchmarks/fleet_sim.py). Phase 13 added optional priority matching and a dispatch margin. Both are inactive in this Phase 12 configuration. The six CSV files and the compressed outcome digest match the original run. The simulator source digest in newly generated provenance differs. Keep the original provenance as the record of that run.

```bash
for table in results/2026-12-11-simulated-fleet/*.csv; do
    cmp "$table" ".lab/fleet/tables/${table##*/}" || exit 1
done
```

## Where the numbers come from

- [Phase 4](../results/2026-12-09-l4-scheduling/report.md) supplies isolated cold and warm time to first token by prompt and hit length. One active stream uses the remaining isolated time divided by output length minus one. With two through eight active streams, the [portable anchors](../experiments/fleet-anchors.json) use native FCFS token delivery times. At each full single-token interval, the lowest-index stream active across the interval supplies the clock. Group by repeat, active count and 8,192-token bins of aggregate live context. Preserve groups of at least 20 intervals. Use groups of at least 100 for decode interpolation to reduce contamination by prefill bursts. Median repeat values define each fitted point. Clamp outside the measured range. Client delivery can include scheduling and transport noise.
- [Phase 2B](../results/2026-12-11-l4-cache-pressure/tiers.csv) supplies 144 KiB per causal token and median pinned-memory copy time per byte. The simulator prices a full reusable prefix. It omits partial hits, preemption, allocator fragmentation and contention for the PCIe bus. Each request reserves the full remaining input and output footprint up front. One 2,048-token prefill chunk runs at a time and advances each existing decoder one token. Chunk time divides measured first-token cost evenly over chunks. A decode-only step advances every resident stream at one fitted batch cost.
- [Phase 8](../results/2026-12-10-l4-state-reuse/registrations.csv) gives frozen-state bytes (18 KiB per rendered token), GPU registration time and CPU offload cost. [Phase 8.6 calibration](../results/2026-12-11-l4-decision-scheduling/calibration.csv) supplies restore costs and question service at widths one and four for 1,037 and 4,109 tokens. Interpolate linearly over batch and length. For shorter states use the shortest query cost and interpolate registration toward that fixed cost at zero length. The fitted query combines backbone and readout. Registration and query timings use different client boundaries.
- [Phase 9C](../results/2026-12-11-l4-trace-replay/decisions.csv) supplies the full-pass Decider correctness flag by payload digest using the first serial cold replay. The two cancelled cases retain their withdrawals. The fitted sizes use recorded cache totals. The short development handoff and two-state held-out handoff imply 64 and 1,776 rendered tokens. Verification adds the average excess of 54 tokens to each proxy. Lengths are approximate. Each change still uses a distinct full snapshot hash. The simulator never generates an answer or a probability vector.

To rebuild only the compact anchors from already restored private archives, run `uv run --frozen python benchmarks/fleet_calibration.py "$PHASE4_OUT" "$PHASE9C_DECIDER_OUT"`. It checks both pinned manifests and every file before extracting timing bins and state byte totals. The regular run reads the committed file. [Provenance](../results/2026-12-11-simulated-fleet/provenance.json) records the fitted values and input hashes.

## Clock and routing

The event heap orders arrivals, service completions, transfers and timeouts by timestamp then insertion order. Each worker chooses work after all queued events at that instant. It can run a single batch, shared token step or model change. Decision queries wait up to 4 ms from release to form batches of up to four equal-length requests with the same key or already-resident peers. A missing state and its first batch occupy the worker together. Encodes cannot be interrupted. Each queue accepts up to 12 waiting decision operations. A withdrawal or expiry in the queue removes the offer. A caller lost during active work consumes the remaining compute and earns no credit. The archive records worker completion for such cases. The generation queue permits all offers.

LRU eviction protects active causal entries and the states of a dispatch. Each worker has a 76,800-token generation budget or a 256 MiB decision cache, plus a host cache twice that size. A demotion and a subsequent promotion each incur measured copy costs. These are application budgets after weights and working memory. A model switch drains active work, clears both caches and changes budget. Placements have the following meanings.

| Policy | Rule |
|---|---|
| Round robin | Rotate through eligible workers. |
| Fewest | Count waiting and active requests. |
| Least work | Estimate outstanding service from queued isolated costs and shared remaining decode work. |
| Locality | Prefer GPU, then CPU, then a miss. Break ties by estimated work. |
| Priority | Route urgent arrivals by queued urgent count and next service opportunity. Move them ahead of pending ordinary jobs. |
| Predicted | Add the incoming isolated service estimate, including its local cache and switch cost, to outstanding work. |
| Replicate | Use predicted routing. After a second observed visit, try one extra copy to the least loaded unseeded peer. Charge the transfer even if the peer fills up before delivery. |

Stage splits and strict service pools use predicted routing within the eligible pool. Generation sends the entire prompt KV after the first token. Questions with a local consumer hit stay on that side. Other queries go to an encoder and send the frozen state to a consumer. A shared serialized link charges 0.25 ms plus bytes divided by assumed throughput. In-flight buffers are outside the cache budget. Peer transfers assume no extra GPU copy work. These costs, switch times and relative service perturbations are scenarios.

## Reading the tables

For generation, count a win only if both Phase 5 deadlines hold. For decisions, count only correct, timely completions under the Phase 9C labels. Cold registrations occupy resources separately. Count all query offers in the denominator and end the clock after the release window, drain and last transfer. Per-class goodput uses that same clock. The queue statistic ends at first service. End-to-end and first-token percentiles use completed or first-token-bearing requests, respectively. The holdout decision statistic uses Phase 8.6's nearest-rank convention. Fleet percentiles interpolate. Jain's index uses per-class attainment. Its value can be high when every class performs poorly.

In `policies.csv`, wins and offers sum three repeats. Pooled attainment divides those totals. Other policy values are medians with ranges for rates and attainment. The mixed-placement experiment emits two track rows per run. Both use the whole fleet clock and cost. Count fleet costs, switch totals and network traffic only once per run. The worker table reports cache peaks, including reserved active KV, and busy fraction over that interval.
