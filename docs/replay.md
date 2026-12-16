# Reproduce the measurements

The [workload configuration](../experiments/baseline.json) fixes the seed, prompt sizes, generation length, arrivals and repetitions. The [model manifest](../serving/models.env) pins all three model revisions and the vLLM image digest. The Decider image has its own hash-locked Linux environment. The engines occupy the GPU sequentially. The fixed-concurrency sweep records throughput, TTFT, end-to-end latency and per-stream decode speed. The open-loop and burst trials timestamp arrivals independently of completion.

The raw SSE events retain token IDs when supplied. Client gaps between single-token events and native engine inter-token histograms are recorded separately. Content-only tokenizer timing excludes the chat template and HTTP handling. Native queue and prefill histograms are differenced over each measurement window. The overhead trial alternates route order and reports the median within-pair difference. Rebuild the summary with `uv run --extra trial python benchmarks/report.py PATH_TO_RUN`. Open the copied tracking database with `uv run --extra trial mlflow server --host 127.0.0.1 --backend-store-uri sqlite:////absolute/path/to/mlflow.db`.

[Gateway feature contract](../plans/gateway-contract.md)

### Phase 8.5 decision context replay

[Phase 8.5 results and Qwen3 prefix-cache comparison](../results/2026-12-11-l4-decision-context/report.md)

The [contract](../plans/phase8.5-context-contract.md) fixes the splits, latency targets, historical controls and quality gate. The [constructed fixture](../experiments/agent-decisions-v1.json) defines 18 two-step sessions. The [builder](../benchmarks/decision_context.py) consumes only evidence available at the current step. The summary policy uses the latest matching update verbatim. The structured policy retains every matching update, with the ordered action catalog supplied by the native question.

After provisioning one worker with the live run procedure, run these arms sequentially on that worker. The Decider arm prepares the pinned decision tokenizer used to generate every arm's ticket anchors.

```bash
LAB_PHASE85_ARM=decider make live-phase85
LAB_PHASE85_ARM=off make live-phase85
LAB_PHASE85_ARM=on make live-phase85
```

Each invocation prints a private run directory and verifies the downloaded SHA256SUMS. Use the three collected directories in the order below. The reducer checks all scheduled sessions, candidate order, reference inputs and cold Qwen hit counts. For a Decider-only result omit the Qwen arguments.

```bash
python3 benchmarks/context_report.py .lab/<decider-run>/out/context-decider .lab/context-tables \
  --qwen .lab/<cache-off-run>/out/context-off .lab/<cache-on-run>/out/context-on
```

Pass `--phase7-control .lab/<historical-split-run>/out/qwen` to also check all 160 historical prompt hashes and compare choices with the Phase 7 archive. Generate the figure and local tracking runs with `uv run --frozen --extra trial python benchmarks/context_figures.py .lab/context-tables --tracking .lab/context-tracking`.

Each session starts with an empty application cache. The first decision is offered at session start and the second immediately after its predecessor returns. Registry cleanup counts toward measured session elapsed time. Model startup and instrumentation between sessions are outside the timed interval. Relative arrivals represent causal ordering in constructed traces. The experiment measures one client and imposes no competing background load.

### Phase 9A generative decision replay

[Measured outcomes, historical controls and teardown](../results/2026-12-11-l4-generative-decisions/report.md)

The [Phase 9A contract](../plans/phase9a-decision-baseline.md) fixes the models, ticket controls, compact-context comparisons, cache conditions and SLOs. After an authorized `scripts/lab provision`, run each arm once on the same worker. Each invocation writes a separate source snapshot and checksummed result directory.

```bash
for arm in decider qwen3-off qwen3-on qwen35-off qwen35-on; do
  LAB_PHASE9A_ARM="$arm" make live-phase9a || break
done
```

Collect each run’s `out/` contents under a directory named for its arm. Pass their common parent and the Phase 7 representation archive’s `qwen/` directory to the reducer. The ticket table separates service time from the cost of cold registration. On the agent fixture, every offered decision counts toward attainment. Native hit tokens come from the completion response. The Decider payload and Qwen prompt hashes are checked separately.

```bash
python3 benchmarks/generative_decision_report.py .lab/phase9a-restore \
  .lab/phase7-control-archive/qwen .lab/phase9a-tables
```

Plot the three matched context policies and record all twenty treatments in local MLflow. Each tracking run contains both primary outcomes, accuracy, calibration metrics and p95 latency.

```bash
uv run --frozen --extra trial python benchmarks/generative_decision_figures.py \
  .lab/phase9a-tables --tracking .lab/phase9a-tracking
```

The reducer also writes per-question ticket choices and probability drift against each model’s own fresh single-question reference. The registration crossover table charges one client-observed registration to the first query and accumulates the measured serial request times. A sustained crossover is the first question at which cumulative time is lower and stays lower through the last observed question.

### Phase 9B candidate reuse

[Phase 9B results and paired catalog controls](../results/2026-12-11-l4-candidate-reuse/report.md)

The [contract](../plans/phase9b-candidate-reuse.md) fixes the Phase 9A payloads and describes the catalog edit, reorder and batch controls. On an authorized worker, run `make live-phase9b`. This stages the pinned contrastive implementation and its head checkpoint, starts the frozen Qwen3-8B pooling server, and runs both cache treatments on the same worker. The runner reports the private run directory and verifies its manifest. Regenerate the evidence tables from the repository root.

```bash
python3 benchmarks/candidate_report.py .lab/<run>/out .lab/phase9b-tables
uv run --frozen --extra trial python benchmarks/candidate_figures.py .lab/phase9b-tables \
  --tracking .lab/phase9b-tracking
```

The reducer checks every offered session, candidate order, hit count, cached vector byte count and held-out payload digest against the published Phase 9A reference.

### Phase 9C realistic agent trace replay

The [measurements and crossover analysis](../results/2026-12-11-l4-trace-replay/report.md) cover eight decision paths on one NVIDIA L4. The [versioned fixture](../experiments/agent-replay-v1.json) contains constructed handoffs and artifact-verification sessions. Use the [contract](../plans/phase9c-trace-replay.md) for deadlines, cache lifetime and cancellation semantics. Each backend runs a development replay before the held-out serial and four-agent arrival profiles. The cold cohort starts with an empty application cache. The warm cohort immediately repeats those offers. Both include client waiting and drain already dispatched calls.

On one authorized Oregon worker, run the four invocations sequentially. Record each private run directory printed by the launcher. Collect each invocation’s verified `out/` contents under its arm name in a common directory, then run the reducer and plotter.

```bash
for arm in decider qwen35-off qwen35-on clm; do
  LAB_PHASE9C_ARM="$arm" make live-phase9c || break
done
python3 benchmarks/trace_report.py .lab/phase9c-restore .lab/phase9c-tables
uv run --frozen --extra trial python benchmarks/trace_figures.py \
  .lab/phase9c-tables --tracking .lab/phase9c-tracking
```

The reducer reconstructs the offered case set, visible evidence, catalog and input hashes from the fixture. It checks responses against the native candidate catalog and includes every offer in attainment. The crossover table compares elapsed time since the same trace’s root arrival at two, four and six offered decisions. Use the [live run procedure](live.md) for provisioning, archive verification and teardown.

### Phase 8.6 decision scheduling and overload

[Live measurements, policy tradeoffs and teardown](../results/2026-12-11-l4-decision-scheduling/report.md) · [State API and scheduling flags](../docs/phase8-state-reuse.md#phase-86-scheduling-extensions)

The [experiment contract](../plans/phase8.6-scheduling.md) defines the clocks and cancellation semantics. The [open-loop driver](../benchmarks/dispatch_trial.py) runs the state scheduler and pinned CUDA backend in the same container. It measures the scheduler directly, including release lag and work still running after a withdrawal. HTTP transit is outside the measurement.

After provisioning one authorized worker with the [live procedure](live.md), run the following commands. Replace the run directory with the verified private archive. The launcher performs a smoke decision first, followed by service calibration, fresh references, cancellation, interference, batching, cache pressure and open-loop recovery.

```bash
make live-phase86
python3 benchmarks/dispatch_report.py .lab/<run>/out/dispatch.jsonl .lab/phase86-tables
uv run --frozen --extra trial python benchmarks/dispatch_figures.py \
  .lab/phase86-tables --tracking .lab/phase86-tracking
```

Each policy sees the same held-out handoff and verification offers in two passes. The replay preloads the two or twelve trace states and independently offers seven cold registrations per ramp. Fixed stage offsets allow later arrivals even while an earlier request is queued. The [workload definition](../benchmarks/dispatch_cases.py) pins the rates and service classes. Every decision stays in its class denominator, including rejected and withdrawn requests.

### Phase 11 unified inference gateway

[Results and archive verification](../results/2026-12-11-l4-unified-gateway/report.md) · [API, trust boundary and admission settings](../docs/phase11-gateway.md) · [Contract](../plans/gateway-contract.md)

Run `make check` for the CPU and loopback TCP tests. For a paid run, use the [live procedure](live.md) with one authorized Oregon worker. Run `make live-phase11` in place of `make live`. The launcher stages a checksummed source archive, starts one gateway and cycles through native Decider, the state server and vLLM on the same GPU. Verify the archive and run `scripts/lab teardown` promptly. Reduce the restored archive locally with the following commands, replacing the run directory with the private invocation directory.

```bash
uv run --frozen python benchmarks/gateway_report.py .lab/<run>/out .lab/phase11-tables
uv run --frozen --extra trial python benchmarks/gateway_figures.py \
  .lab/phase11-tables --tracking .lab/phase11-tracking
```

The paired comparison uses 48 held-out decisions per pass in waves of 1, 4 and 24. Tables retain every offer in the delivery denominator. Only matched completions enter latency and probability deltas. The [historical archive note](../results/2026-12-11-l4-unified-gateway/report.md#archive-integrity) explains the separate final log checksum for the December 11 run.

### Phase 2B sustained cache pressure and storage tiers

[Measured results](../results/2026-12-11-l4-cache-pressure/report.md) · [Procedure, workload and historical retry](../docs/phase2b-cache-pressure.md) · [Experiment contract](../plans/phase2b-cache-pressure.md)

The CPU checks verify historical input hashes, trace order, block accounting, incomplete scheduler logs and snapshot identity. For a paid run, use `make live-phase2b` on one authorized worker following the [live procedure](live.md). Restore the private evidence and verify teardown. For a complete single invocation, regenerate the tables and plot with these commands.

```bash
uv run --frozen python benchmarks/pressure_report.py .lab/<run>/out .lab/phase2b-tables
uv run --frozen --extra trial python benchmarks/pressure_figures.py \
  .lab/phase2b-tables --tracking .lab/phase2b-tracking
```

### Phase 10 focused SGLang comparison

[Measured results](../results/2026-12-11-l4-sglang/report.md) · [Matched controls and replay](../docs/phase10-sglang.md) · [Experiment contract](../plans/phase10-sglang.md)

Run `make live-phase10` on a single authorized lab worker. SGLang runs six configurations sequentially. The comparison uses the existing vLLM archives for cache pressure, prefill contention and scheduling. The [reproduction guide](../docs/phase10-sglang.md#restoring-measurements) lists the four verified control directories needed for offline analysis. The normal test suite needs neither the archives nor a GPU.

### Phase 12 calibrated fleet simulation

[Simulated policy comparisons and holdouts](../results/2026-12-11-simulated-fleet/report.md) · [CPU replay and assumptions](../docs/phase12-simulation.md) · [Validation contract](../plans/phase12-fleet.md)

Run `uv run --frozen python benchmarks/fleet_report.py .lab/fleet/tables --archive .lab/fleet/outcomes.jsonl.gz` from the repository root. All calibration inputs are local. Phase 12 launches zero workers. It models shared GPU time, cache pressure, decision queues and transfers across virtual workers. Decision p95 missed its held-out error target.

### Phase 13 decision latency

[Why the simulator missed p95](../results/2026-12-11-l4-decision-tail/report.md) · [Reproduction guide](../docs/phase13-decision-tail.md) · [Experiment contract](../plans/phase13-decision-tail.md)

Run `uv run --frozen python benchmarks/tail_report.py .lab/tail-replay --portable results/2026-12-11-l4-decision-tail` for a CPU replay of the original FIFO errors and 24 timing trials. Use `make live-phase13` only on an authorized lab worker. The experiment changes the peak cold registration time and records actual batch membership without changing the serving scheduler.

## Phase 15 routing and cache feedback

[Two-L4 results](../results/2026-12-12-l4-routing/report.md) · [CPU pilot](../results/2026-12-12-routing-pilot/report.md) · [Paired test design](../plans/phase15-routing.md) · [Reproduction and live procedure](../docs/phase15-routing.md)

Run `uv run --frozen python benchmarks/route_pilot.py .lab/phase15/pilot` to compare estimated remaining work with fixed routing rules and replay a single off-owner placement. The pilot uses existing L4 timings. The separate GPU client requires an approved pair and measures actual cache hits, scheduled tokens and block recycling.

## Phase 16 generation contract

[Offline results and replay instructions](../results/2026-12-12-engine-contract/report.md) · [vLLM and SGLang results](../results/2026-12-12-l4-engine-contract/report.md) · [Live design](../plans/phase16-live.md) · [Replay](../docs/phase16-engine-contract.md)

The prototype converts single-user chat and rendered completion inputs into a common generation request. It checks prompt identity, output masks, sampling settings and ordered token streams against CPU fixtures and archived measurements. The live comparison keeps chat at the edge, sends token IDs with a finite output grammar and greedy sampling through each engine adapter, and measures the effect of dropping the grammar.

## Phase 17B prefix replication

[Two-L4 results](../results/2026-12-13-l4-replication/report.md) · [Frozen experiment](../plans/phase17b-prefix-replication.md) · [CPU forecast and live procedure](../docs/phase17b-replication.md)

The paired driver compares seven policies on matched arrivals with independent caches. It charges proactive second prefills to the same clock as user requests. A separate serial replay compares forced cold placement with measured queue delay. Use `make live-phase17b` only on an approved pair after preparing the private inputs.

## Phase 18 forecast-driven fleet planning

[Simulated results](../results/2026-12-12-simulated-planning/report.md) · [Design](../plans/phase18-fleet-planning.md) · [CPU replay](../docs/phase18-fleet-planning.md)

Run `uv run --frozen python benchmarks/planning_report.py .lab/phase18/replay --archive .lab/phase18/replay/outcomes.jsonl.gz` to compare seven allocations across two models, four service tiers and a fixed worker budget. This local experiment ran before Phase 17. It requires no credentials or GPUs.

## Phase 18B hybrid planning

[Simulated results](../results/2026-12-12-simulated-hybrid/report.md) · [Design](../plans/phase18b-hybrid.md) · [CPU replay](../docs/phase18b-hybrid.md)

The hybrid switches from a seasonal forecast to recent demand when forecast error rises. The replay compares 15-, 30- and 60-minute error windows, measures the return to forecasting and checks interactive and urgent deadlines separately.

## Phase 18C switching limits

[Simulated results](../results/2026-12-12-simulated-switching/report.md) · [Criteria](../plans/phase18c-switching.md) · [CPU replay](../docs/phase18c-switching.md)

The 15-minute fallback test checks how often the planner switches on recurring days and whether it can still respond to late disruptions. The comparison includes a hard daily cap and a higher entry threshold.

## Phase 18D persistent demand changes

[Simulated results](../results/2026-12-12-simulated-persistent/report.md) · [Criteria](../plans/phase18d-persistent.md) · [CPU replay](../docs/phase18d-persistent.md)

The 15-minute rule at 0.75 is tested on one- and two-level changes against paired unshifted days. The report separates detection, time in fallback and on-time delivery during the change from full-day outcomes.

## Phase 18E forecast errors by tier

[Simulated results](../results/2026-12-14-simulated-tier-errors/report.md) · [Criteria](../plans/phase18e-tier-errors.md#frozen-trial) · [CPU replay](../docs/phase18e-tier-errors.md)

The two-miss rule passed the response test for every sustained change, but missed four service targets and both switching limits. The replay separates the cost of waiting for confirmation from delivery later in the shift.

## Historical evidence and public files

The [experiment directory](../results/README.md#experiment-directory) links each report to a procedure. Run examples from the repository root. The ten lesson calculations require only the published tables. The Phase 12 simulation, Phase 13 portable replay, Phase 18 series, updated L4 simulator and Phase 24 pricing can run from this distribution. Some other commands require downloading pinned public inputs, collecting new measurements or restoring the exact original worker archives. Original worker archives are unavailable here. A historical checksum match requires the corresponding historical inputs. A new collection has its own run identity and timing.

[PUBLIC.sha256](../PUBLIC.sha256) covers every distributed file except the inventory itself. Run `python3 scripts/check_repository_rails.py` to check the checkout against it. [Public edits](public-edits.json) records historical and distributed SHA-256 values for referenced files whose public text or metadata changed. This preserves the input chain checked by subsequent replays. Numeric tables are unchanged. Commit fingerprints in original run records identify the collection builds. They are not revisions to check out here. Other historical hashes may refer to earlier versions of the code or artifacts that are not distributed.
