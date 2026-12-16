# Phase 8.6 · Decision scheduling and overload on one L4

Protecting urgent capacity raised correct on-time delivery from **263/384 (68.5%) under FIFO to 313/384 (81.5%)**. Throughput rose from **5.89 to 7.01 correct on-time decisions/s**. The gain came with a drop in accepted cold registrations from 26/28 to 16/28. The workload combines two constructed four-agent workloads and two repeats per policy. Its 384 offers per policy reuse 48 distinct labeled decisions.

Use cache-aware priority with the work limit and three protected slots for the next gateway experiment when serving ready states takes priority. Keep the simple priority policy as the comparison when every cold registration matters. It admitted all 28 and delivered 287 decisions correctly on time. Earliest-deadline ordering added no consistent gain over the reserve policy. It trailed by two decisions on the first repeat and led by one on the second. The server keeps FIFO as its default.

## Open-loop ramp

| Policy | Correct on time / 384 | Per second | Urgent / 192 | Regular / 192 | Registrations / 28 | Peak attainment | Recovery attainment |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| FIFO | 263 | 5.89 | 121 | 142 | 26 | 17.7% | 81.3% |
| Cache-aware priority | 287 | 6.43 | 136 | 151 | 28 | 58.3% | 65.6% |
| Priority + work limit | 305 | 6.83 | 143 | 162 | 20 | 61.5% | 81.3% |
| Work limit + urgent reserve | 313 | 7.01 | 160 | 153 | 16 | 63.5% | 87.5% |
| Reserve + earliest deadline | 312 | 6.99 | 160 | 152 | 16 | 62.5% | 87.5% |

Every policy started at 87.5% attainment under low load. Adding the reserve to the work limit traded nine regular successes for 17 urgent successes. The reserve policy returned to its low-load attainment during recovery and saw zero queue expiries and zero caller timeouts. Its 23 rejected decisions and 16 withdrawals still counted against attainment. The work-only policy delivered the most regular decisions correctly on time. [Per-class rates and denominators](policies.csv) · [Phase results](phases.csv)

The initial registrations took a mean 255 ms for the two handoff states and 1.63 s for the 12 verification states. Charging that fill to each ramp reduced FIFO to 5.43/s and the reserve policy to 6.46/s. Cold operations injected during the ramp always count toward elapsed time. A 4K encode costs approximately 536 ms under the calibrated estimator. The reserve policy gives ordinary work 487.5 ms of queue capacity, so that encode cannot enter even an empty queue. A different path for oversized registrations would be needed to serve them under this budget.

![Measured blocking, batch duration, second-pass cache hits and attainment through overload and recovery](dispatch.png)

## What blocked urgent decisions

| Cold state | Mean encode | Urgent wait | Urgent service |
| --- | ---: | ---: | ---: |
| 1K | 123 ms | 123 ms | 51 ms |
| 4K | 614 ms | 614 ms | 50 ms |
| 8K | 1,704 ms | 1,703 ms | 51 ms |
| 16K | 4,556 ms | 4,556 ms | 51 ms |

The urgent question arrived just after a cold encode began. By 4K, waiting alone exhausted its 500 ms target. Reordering pending work cannot interrupt this non-preemptive operation. These probes measure near-start blocking, so a uniformly timed arrival during an encode would generally wait less. [Two repeats per length](blocking.csv)

The scheduler used the measured single-query anchor of 49.64 ms, 133.68 ms per 1,024 encoding tokens and 0.140 ms per MiB of CPU restore. Row, question-token and candidate counts adjust the query estimate. The queue charges each request individually before grouping. At 4K, one question against a GPU-resident state took 49.8 ms. Four concurrent one-question requests shared a 76.8 ms dispatch. Four simultaneous four-question calls took 376.2 ms. CPU restoration added about 8 ms of transfer at that length. The linear encoding estimate substantially underestimates the separate 16K probe. [Calibration measurements](calibration.csv)

## Batching and output agreement

For eight requests staggered one millisecond apart, same-handle batching took 408 ms with no collection delay. Equal-length mixed-state batching took 312 ms with a 1 ms window. Searching the queue for matching lengths with an 8 ms window reduced the burst to two dispatches and 159 ms. The adaptive window took 200 ms in this pattern. The ramp uses 4 ms for every policy. These collection results apply to the tested arrival spacing and the 1K and 2K position offsets. [Batching sweep](batching.csv)

All 240 batching-control choices and all 1,626 completed ramp decisions agreed with their fresh full-pass choices. The maximum absolute candidate-probability shifts were 0.0063 and 0.0203 respectively. The smallest fresh winning margin among completed ramp decisions was 0.1341. The earlier Phase 8 near tie remains a separate regression control. Model agreement and label correctness differ. [Phase 8 choice changes](../2026-12-10-l4-state-reuse/choice-changes.csv) · [Per-offer comparisons](offers.csv)

## Memory, withdrawal and recovery

The 12 verification states occupied 205.54 MiB. Replaying them in the same order produced **0/12** second-pass hits at both 48 and 128 MiB, and **12/12** at 256 MiB on each tier. At 128 MiB, six entries remained resident at the end of the first pass, but sequential eviction removed each before its next use. Each simultaneous registration pair returned a single handle, and expiry removed idle entries after the sweep. No stale handle resolved to a replacement. [Cache pressure by tier](pressure.csv)

Peak queue depth was 12. The ramps sampled up to 126.69 MiB reserved for pending encodes, with up to 423.14 MiB resident at drain. The batching sweep's largest temporary KV copy bound was 144.91 MiB against a 512 MiB cap. Across ramps, the device allocator peaked at 10,015.73 MiB allocated and 13,298 MiB reserved. The highest allocated peak across all controls was 11,432.02 MiB. These allocator totals include model and scratch memory and overlap the KV accounting. All 20 ramps ended recovery with an empty sampled queue. Every run drained to zero leases with zero reported CUDA out-of-memory events. [Run counters](runs.csv)

Of 1,920 offered decisions, 1,626 completed, 162 were rejected, 54 expired in the queue, 73 were withdrawn and five hit the caller timeout. Some offers scheduled for withdrawal had already been refused. The scheduler discarded 24 late or cancelled results from shared dispatches. Their marginal GPU cost is unresolved. In two isolated cancellation probes, the queued request released its lease and the in-flight request still consumed 55.1 and 53.3 ms of worker service. [Cancellation probes](withdrawals.csv)

## What ran

The workload replays constructed Phase 9C decision pairs through the state scheduler and the pinned Decider backend on one NVIDIA L4. Each four-agent cohort uses root offsets of 0, 0, 25 and 80 ms. For this open-loop test the three observation snapshots are released at fixed offsets, even if an earlier decision is still in flight. Each phase releases 24 decisions, one with a 15 ms withdrawal. The two handoff states and 12 evolving verification states are preloaded separately. The load generator injects seven distinct cold registrations per ramp. [Pinned arrivals and policy settings](../../benchmarks/dispatch_cases.py) · [Phase 9C fixture](../../experiments/agent-replay-v1.json)

| Phase | Duration | Offered decisions/s | Cold registrations |
| --- | ---: | ---: | --- |
| Low | 4.0 s | 6.00 | 1K |
| Rising | 2.1 s | 11.43 | 1K, 2K |
| Peak | 0.85 s | 28.24 | 4K, 2K, 1K |
| Recovery | 4.2 s | 5.71 | 1K |

Urgent skill, retrieval and tool decisions have 500 ms targets. Regular escalation, completion and next-action decisions have 1,000 ms. The dispatch cutoff leaves one calibrated single-query service estimate before the caller timeout. Earlier queue expiry, caller timeout, rejection, withdrawal, wrong answers and late completions all reduce attainment. Every successful response is scored against its gold action and accepted alternatives. The driver checks the full probability vector against a fresh pass on the same input.

Whole-ramp goodput uses wall time from the scheduled start through the last phase and any extra drain. Both classes share that denominator. Each phase row groups decisions by offered phase and uses its scheduled width. Completions can cross phase boundaries. The elapsed clock includes event-loop lag, rendering, admission, cold interference, service and drain. Model loading, HTTP transport and the initial working-set fill are outside the ramp. Each run records the fill duration. Queue samples are taken about every 20 ms. Dispatch counters capture short-lived queue peaks between samples. [Per-repeat measurements](runs.csv) · [Offered-phase outcomes](phases.csv) · [Every offer](offers.csv)

The five policies share a 12-job queue, equal-offset length buckets, a 4 ms collection window and a non-preemptive device. Priority favors urgent jobs and cache hits, with the oldest waiting job leading after four bypasses. Work adds a 650 ms estimated queue budget. Reserve additionally protects three slots and one quarter of estimated work capacity for priority zero. Deadline keeps both limits and chooses the earliest cutoff with the same bypass bound. FIFO uses the queue cap alone. The second repeat reverses the policy order.

## Run and teardown

The staged runtime came from commit `2fd91bb06c95`. One Oregon g6.2xlarge served the entire run. The termination request came 13.9 minutes after launch, for an estimated $0.23 of compute at $0.9776/hour. Disk, IPv4 and retained storage are additional. Verification of instance termination, root-volume deletion and cutoff removal finished 20.9 minutes after launch. The seven-file private archive and staged source snapshot were restored and verified against their SHA-256 digests. [Provenance](provenance.json) · [Replay instructions](../../docs/replay.md#phase-86-decision-scheduling-and-overload) · [API semantics](../../docs/phase8-state-reuse.md#phase-86-scheduling-extensions)
