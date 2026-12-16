# Overload, goodput and recovery on one L4

Admitting fewer requests increased useful throughput on this four-class workload. Unbounded admission completed all **108** offers, but only **29** met both the first-token and completion deadlines. A 49,152-token outstanding budget admitted **52**, and **all 52** met both deadlines. Median on-time request throughput rose from **1.12 to 2.70 requests/min**, and the time to clear work accepted before the rate drop fell from **300 to 77 seconds**. Cache-aware admission delivered the highest median goodput at **2.82 on-time requests/min and 40.2 useful output tokens/s**. [Policy medians](policies.csv) · [Full repeat data](repeats.csv)

## Goodput across the full trace

A request meets its service-level objectives (SLOs) when its first token arrives and its response completes by the respective class deadlines. Counts sum the three repeats, with 108 offers per policy. Rates are medians of the three full-trace rates. Accepted counts include work subsequently cancelled before dispatch. “Useful” counts only SLO-compliant completions and their generated tokens. The final column includes output from all completions. [Repeat measurements](repeats.csv) · [Policy medians](policies.csv)

| Policy | Accepted | Rejected | Cancelled | Completed | Met both SLOs | Useful req/min | Useful tok/s | All output tok/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Unbounded | 108 | 0 | 0 | 108 | 29 | 1.12 | 11.9 | 61.9 |
| Bounded queue | 68 | 40 | 0 | 68 | 36 | 1.83 | 32.5 | 50.6 |
| Token budget | 52 | 56 | 0 | 52 | 52 | 2.70 | 38.1 | 38.1 |
| Cache-aware | 67 | 41 | 0 | 67 | 50 | 2.82 | 40.2 | 46.9 |
| Priority-aware | 76 | 32 | 0 | 76 | 50 | 2.42 | 35.2 | 44.9 |
| Deadline-aware | 77 | 31 | 22 | 55 | 50 | 2.50 | 39.8 | 47.9 |

Cache-aware admission discounted the seeded prefix when reserving tokens, which let 67 requests through the same nominal budget. It finished 50 on time. Its on-time counts were 18, 18 and 14 across the three repeats, compared with 17, 18 and 17 for the plain token budget. Cache-aware had the highest median rate, while the plain budget delivered the most on-time requests in total. The simple queue cap served more total output than either token policy, but a smaller share met the deadlines. Deadline-aware admission cancelled 22 previously accepted requests as their first-token deadlines expired in the client queue. All five bounded policies avoided engine preemption.

![Useful request and token rates across offered loads and earlier requests still outstanding after the rate drop](goodput-and-backlog.png)

The right panel follows the first 300 seconds after the rate drop. The table below includes clearance times through the last completion, including the 313-second unbounded repeat. Each plotted line is a median across three repeats.

## Which arrivals met their deadlines

Each stage column follows all its arrivals to completion. Counts are pooled across repeats. Clearance time measures how long work accepted before the rate drop remained outstanding. The dots in the figure show all three clearance times for each policy. [Wall-clock windows and arrival cohorts](windows.csv) · [Request-level outcomes](requests.csv)

| Policy | Low, of 12 | Rising, of 24 | Peak, of 48 | Recovery, of 24 | Median clearance | Clearance range |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Unbounded | 12 | 16 | 1 | 0 | 300 s | 299–313 s |
| Bounded queue | 12 | 18 | 1 | 5 | 181 s | 133–181 s |
| Token budget | 12 | 16 | 6 | 18 | 77 s | 44–99 s |
| Cache-aware | 12 | 18 | 3 | 17 | 152 s | 95–171 s |
| Priority-aware | 12 | 16 | 6 | 16 | 158 s | 88–168 s |
| Deadline-aware | 12 | 16 | 6 | 16 | 142 s | 140–158 s |

The token budget served 18 of 24 recovery arrivals on time and limited the total reserved input and output tokens across all active and waiting requests. Its queue never registered a waiting request at the sampled instants in any repeat. Unbounded admission carried a median 19 earlier requests into recovery, so the lower arrival rate still left newly arriving work behind a long queue. The shape of that backlog is visible in the preceding figure.

![Arrival-cohort attainment and the time to clear accepted pre-recovery work](attainment-and-recovery.png)

## Where the GPU spent extra work

Preemptions, evicted blocks, missed seed tokens and extra scheduled tokens are totals across three traces. Hit rate, peak queue depth, mean native queue time and mean GPU utilization are median repeat statistics. Queue depth includes client admission and native engine waiting. [Repeat counters](repeats.csv) · [Time series](telemetry.csv)

| Policy | Preemptions | Block evictions | Missed seed tokens | Extra scheduled tokens | Input cache hits | Peak waiting | Mean native queue | Mean GPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Unbounded | 11 | 10,526 | 86,016 | 5,126 | 29.3% | 14 | 62.866 s | 100.0% |
| Bounded queue | 0 | 5,578 | 55,552 | 0 | 28.5% | 4 | <0.001 s | 100.0% |
| Token budget | 0 | 4,253 | 62,464 | 0 | 24.3% | 0 | <0.001 s | 94.7% |
| Cache-aware | 0 | 4,705 | 46,528 | 0 | 28.3% | 3 | <0.001 s | 100.0% |
| Priority-aware | 0 | 5,113 | 33,920 | 0 | 33.3% | 4 | <0.001 s | 100.0% |
| Deadline-aware | 0 | 4,741 | 30,720 | 0 | 26.1% | 4 | <0.001 s | 100.0% |

## Class-level attainment

Each cell counts offers meeting both latency targets out of 27. The class CSV also includes completion throughput, rejection and cancellation rates, and p95 latency among completed requests. [Class measurements](classes.csv)

| Policy | Routing | Interactive | Background | Offline |
| --- | ---: | ---: | ---: | ---: |
| Unbounded | 10 | 7 | 9 | 3 |
| Bounded queue | 5 | 8 | 11 | 12 |
| Token budget | 15 | 11 | 13 | 13 |
| Cache-aware | 11 | 13 | 14 | 12 |
| Priority-aware | 12 | 15 | 12 | 11 |
| Deadline-aware | 7 | 17 | 15 | 11 |

The deadline-aware policy met the most interactive and background deadlines, while the plain token budget met the most routing and offline deadlines. Phase 4's native priority scheduler gave routing requests a 4.8-second p95 first token. Here the priority rule acted only before admission to native FCFS. Twelve of 27 routing offers met both deadlines under that rule, and 15 of 27 did so with the token budget. The Phase 4 FCFS trace delivered 63.9 total output tokens/s. The Phase 5 unbounded ramp delivered 61.9 total and 11.9 on-time output tokens/s. The earlier result measured raw throughput under different arrivals. [Phase 4 scheduling report](../2026-12-09-l4-scheduling/report.md) · [Phase 5 class outcomes](classes.csv)

## Did overload collapse occur?

With unbounded admission the median wall-clock goodput fell from 3.75 to 1.88 on-time completions/min as arrivals rose from 7.5 to 30 requests/min. All three peak windows sampled 100% GPU utilization. All three traces reached 100% KV occupancy, queued 13–15 requests inside vLLM and averaged 61.6–63.3 seconds in the native waiting queue per completion. Only **1 of 48** peak arrivals met both SLOs. Among the 24 new arrivals after the offered rate returned to 2.86/min, **none** met both SLOs. Every request eventually completed. [Arrival cohorts and wall-clock rates](windows.csv) · [Native and admission queue samples](telemetry.csv)

The three unbounded traces recorded **11 preemptions**, **5,126 extra scheduled token positions** and **86,016 previously seeded prompt tokens computed again after cache misses**. Extra scheduler work accounted for **0.62% of 824,676 scheduled positions**. Queueing persisted for 299–313 seconds after offered load dropped, longer than the entire 168-second recovery window. The measurements show useful throughput falling under overload, cache pressure and measurable recomputation. The modest replay share and the finite ramp leave the size of a self-reinforcing recomputation effect unresolved. [Per-repeat scheduler reconciliation](repeats.csv)

## Trace, baselines and measurement

Every trace used Qwen3-4B-Instruct-2507 and vLLM 0.35.0 on one NVIDIA L4. The Phase 4 configuration supplied the BF16 eager model, eight native FCFS sequence slots, 2,048 batched tokens per iteration, an 18,432-token context and native GPU prefix reuse. The input/output pairs were 4,096/10 tokens for routing, 8,192/500 for interactive, 16,384/1,024 for background and 8,192/2,048 for offline. Each trace began with a cleared cache and four excluded prefix seeds. Phase 4's isolated cold and warm service times calibrated deadline prediction. Phase 4's 24 arrivals spanned 9.46 seconds. Phase 5 spread 36 arrivals across four rate windows and instrumented every iteration and block eviction. Cross-phase latency and throughput reflect those workload and instrumentation differences. [Phase 4 report](../2026-12-09-l4-scheduling/report.md) · [Isolated service times](../2026-12-09-l4-scheduling/calibration.csv) · [Phase 5 procedure](../../docs/phase5-overload.md)

| Phase 5 arrival window | Duration | Offers per repeat | Offered requests/min |
|---|---:|---:|---:|
| Low | 84 s | 4 | 2.86 |
| Rising | 64 s | 8 | 7.50 |
| Peak | 32 s | 16 | 30.00 |
| Recovery | 168 s | 8 | 2.86 |

Each policy saw identical request hashes and scheduled arrivals within a repeat. Class order and prefix reuse assignments varied across the three repeats. Each class appeared nine times. Five of those offers used its seeded prefix in repeats one and three, and four used it in repeat two. Each offered request had a first-token and a completion deadline from scheduled arrival. Those limits were 5/10 seconds for routing, 12/45 for interactive, 30/100 for background and 45/170 for offline. A request earned useful tokens only if it completed within both limits. The client applied all admission policies before the same native FCFS engine. The unbounded control sent all 36 finite offers through. The bounded variants allowed four requests in flight and four more waiting, with policy-specific reservation, ordering and deadline rules. [Admission rules](../../docs/phase5-overload.md) · [Workload configuration](../../experiments/overload.json)

The controller recorded latency through the same AWS Session Manager tunnel for all policies. The engine exported native queue time, cache hits, KV occupancy, block evictions and preemptions. GPU utilization samples came from NVIDIA once per second. The engine's numeric per-step context and generation token counts provide a separate reconciliation of scheduled work. After stripping exactly 25,664 seed tokens, the minimum forward work for a completed trace is its uncached input plus generated output minus one per completed request. The final generated token needs no further forward pass. Extra scheduled positions above that minimum measure additional work. Lost seed tokens count the previously primed portion that had to be computed at admission. These measures capture different costs and should be read separately. [Pinned scheduling code](https://github.com/vllm-project/vllm/blob/v0.35.0/vllm/v1/core/sched/scheduler.py) · [Native metric definitions](https://docs.vllm.ai/en/stable/usage/metrics/)

Rates in a wall-clock window credit a request to its actual completion time. Arrival-cohort attainment follows each offer through final drain, including rejections and cancellations as misses. Full-trace rate denominators include the entire 348-second schedule plus any additional drain time. A cohort can have low attainment while the GPU completes timely work from an earlier stage. The arrival ramp shares state across stages. Three finite repeats characterize this mix on one host and constrain conclusions about a sustainable fleet arrival rate.

## Evidence and reproduction

Run `make live-phase5` with an authorized host. Rebuild the tables and figures with `uv run --extra trial python benchmarks/overload_report.py PATH_TO_RUN/out --output OUTPUT_DIR`. The private archive retains the token-ID hashes, stream events, native metric snapshots, per-second GPU samples, numeric iteration logs, model and image pins, source hashes and one finished MLflow record per trace. [Procedure and policy definitions](../../docs/phase5-overload.md)

The first server startup stopped before any benchmark request because the weight download omitted model metadata. The controller then fetched and validated the complete pinned revision. The first bounded-queue attempt revealed two delayed decode-log entries from the preceding unbounded trace. Their contiguous iteration IDs and the next trace's exact seed sequence identify the boundary. Restoring those entries changed the first trace's extra scheduled positions from 3,704 to 3,706. All of its request timings were retained. The bounded-queue trace was repeated on the same L4 with post-timing probes that identify and flush the end of each measured interval. The archive preserves the original captures, the boundary evidence, and the excluded attempt separately.

An independent S3 restore verified all **640 files** against the manifest, including all 18 finished MLflow records. The checksum manifest SHA-256 for run `20261210T165943Z-e00be81b` is `1d54ffb848cdb2e5179869a2280dd4d3b26704632468523215aafab0adb7aa67`. All 648 offers reconciled to 426 completed, 200 rejected and 22 cancelled before dispatch. Every completed stream returned its full requested token count, totaling 3,866,624 input and 368,372 output tokens. The largest release delay was 12.2 ms, and the periodic collector recorded zero missed scrapes. The six CSVs and both figures regenerated byte for byte from the raw measurements.

## Teardown and compute cost

The single Oregon g6.2xlarge launched at 8:51:52 a.m. Pacific on December 10, 2026. EC2 recorded the termination request at 11:31:37 a.m. By 11:38:27 a.m., EC2 confirmed termination, the 220 GiB root volume was gone and the cutoff schedule had been removed. Terraform reported four temporary resources destroyed. The private S3 archive remains available.

At the verified Oregon Linux on-demand rate of $0.9776/hour, the 2 hours 46 minutes 35 seconds from launch through cleanup verification bound instance compute at **$2.72**. EBS, public IPv4 and retained S3 storage are additional charges.
