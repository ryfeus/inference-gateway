# Phase 17B · Should a router make a second copy?

[Experiment contract](../../plans/phase17b-prefix-replication.md#frozen-trial) · [Replay](../../docs/phase17b-replication.md) · [Frozen predictions](../../experiments/replication-freeze.json) · [Provenance and cleanup](provenance.json)

**Keep proactive copying off for this workload.** Across nine paired ramps on two NVIDIA L4s, predicted placement delivered **238/324** correct answers on time. Adding a second prefill delivered **230/324**, raised computed prefill by 10.7% and displaced 1,974 more cached blocks. The copy policy tied the predictor on timely count five times and lost four times. It never beat both predicted placement and fixed ownership on count and rate in the same repeat. Each pressure level required two such wins in three repeats.

## A moving hotspot under continuous batching

Each worker ran a full Qwen3-4B-Instruct-2507 replica with vLLM 0.35.0, BF16, eight active sequences and a 2,048-token iteration budget. Each 36-request ramp mixed routing, interactive, background and offline traffic. We multiplied Phase 5 release intervals by 0.08 to exercise the pair under load. We retained the original class deadlines for both the first token and the complete stream. All 2,268 labeled offers returned the correct first letter and requested token count. Every first-token deadline hit also met the completion deadline.

The eight reusable 4K records need 16K per balanced owner. Each worker had space for six, four or three of them plus two blocks for the null block and a tail. Unique 8K prompts, live streams and suffixes compete for that space. “Below” refers to the reusable set alone. Each cell shows the correct count out of 108 and the useful rate per second through final drain, pooled over three repeats.

| Placement | Below · 24K | At capacity · 16K | Above · 12K |
|---|---:|---:|---:|
| Round robin | 92 · 0.553 | 81 · 0.373 | **72** · 0.257 |
| Fewest outstanding | 90 · 0.700 | 81 · 0.530 | 62 · 0.284 |
| Least estimated work | 93 · 0.695 | 78 · 0.439 | 69 · 0.312 |
| Fixed owner | 94 · **0.835** | 77 · 0.520 | 59 · 0.305 |
| Cache first | **95** · 0.788 | **84 · 0.557** | 70 · **0.369** |
| Predicted completion | 92 · 0.691 | 78 · 0.439 | 68 · 0.314 |
| Predicted + copy | 90 · 0.682 | 76 · 0.429 | 64 · 0.297 |

![Timely answers and useful throughput for fixed ownership, cache first and predicted completion with and without copying](placement.png)

Cache first led the combined labeled ramps with 249/324 at 0.540/s. Fixed ownership had the highest rate below capacity. Above capacity, round robin returned two more timely answers than cache first but needed 280 seconds across the three runs versus 190 seconds. Alternating assignments always sent the two hot positions of each quartet to the same worker. This ordering favors round robin for reuse and makes the result sensitive to the trace.

### Where the extra work went

The router estimated residency from completed requests. On the second observation of a shared prefix it could prefill that prefix on the opposite worker, with a fresh 32-token suffix and one generated token. No KV crossed the network. The 32 extra requests computed all 132,096 prompt tokens. They occupied 648 summed seconds from client start to completion, including overlapping waits. Of 25 later requests to a copy target for the same key, 18 saw a full hit. Ordinary traffic could also have put those blocks there.

| Nine labeled ramps | Predicted | Predicted + copy |
|---|---:|---:|
| Correct by both deadlines per second | 0.451 | 0.439 |
| Logical offers with a full observed prefix hit | 102 | 105 |
| Predicted warm but missed full prefix | 25 | 36 |
| Predicted cold but hit full prefix | 65 | 49 |
| Computed prefill tokens including internal traffic | 1,192,448 | 1,320,256 |
| Cached blocks removed before reset | 13,979 | 15,953 |
| Mean absolute assignment imbalance | 9.9% | 6.8% |
| Mean unfinished calls at recovery | 21.3 | 22.8 |
| Mean time to finish earlier calls after recovery began | 31.1 s | 32.2 s |

The copy policy changed 61 of 324 logical placements. The difference in computed work includes that rerouting. Logical requests saved 4,288 computed tokens, offsetting only a small part of the extra prefills. Balance improved while the queue took longer to clear. At 24K, 16K and 12K respectively, pooled p95 time to first token moved from 16.00, 27.54 and 40.35 seconds to 14.98, 27.88 and 39.73 seconds. A shorter pooled tail alone did not improve delivery.

Across 81 offers per class, copying lost four interactive answers (47 to 43), three background answers (77 to 74) and one routing answer (33 to 32). Both policies delivered all 81 offline answers. The eight lost answers split evenly between peak and recovery. Counts tied during low and rising demand. Compared with fixed ownership, copying gained six routing answers and lost six interactive answers. For the heaviest pressure it beat fixed ownership by five answers overall, but the predictor alone beat copying by four.

[Per-repeat results](groups.csv) · [Within-repeat tests](comparisons.csv) · [Class, stage, first-token and gap distributions](breakdown.csv) · [Worker counters and GPU samples](replicas.csv)

## Public trace replay

We replayed the same short [Mooncake FAST’25 window](../../docs/phase17a-residency.md#prepare-the-paired-inputs) as Phase 17A with 32K per worker, synthetic token blocks and capped lengths. These scores measure timely, structurally valid streams. The trace supplies no semantic answers. All 567 streams completed.

| Policy | Valid on time / 81 | Valid on time per second |
|---|---:|---:|
| Fixed owner | 47 | 0.747 |
| Fewest outstanding | 47 | 0.631 |
| Round robin | 45 | 0.584 |
| Cache first | 40 | 0.635 |
| Least estimated work | 39 | 0.620 |
| Predicted completion | 39 | 0.617 |
| Predicted + copy | 38 | 0.597 |

All requests in each predictor run were dispatched before its first completion. The two predictor variants made identical placements and issued **zero copies**. Their one-answer difference illustrates runtime variation. This window cannot establish the effect of active replication. Fixed ownership delivered 8/21 hot requests and 39/60 other requests. The predictor delivered 6/21 and 33/60.

## A single cold placement can still cause further misses

The [Phase 15 intervention](../../docs/phase15-routing.md#how-to-read-a-live-replay) used one in-flight request per worker and a 150 ms deadline. It tested 36,864 regular offers in 144 groups. Each group included a separate unscored trigger. The delay control occupied the same queue for the measured cold service time without changing the cache.

| Cyclic order unless marked | Correct on time / 768 | Per second | Follow-on misses | Computed prompt tokens |
|---|---:|---:|---:|---:|
| Remaining work, clean | 768 | 14.12 | 0 | 24,576 |
| Remaining work, matched delay | 762 | 14.01 | 0 | 24,576 |
| Remaining work, cold | **226** | **4.15** | **356** | **389,120** |
| Cold + one spare 1K slot per worker | 762 | 14.00 | 0 | 24,576 |
| Cold + shuffled order | 698 | 12.82 | 30 | 55,296 |
| Cold + fixed ownership | 594 | 10.92 | 48 | 73,728 |
| Cold + deadline guard | 744 | 13.67 | 17 | 41,760 |

![After a cold placement the remaining-work router missed all deadlines through the middle sweeps. The matched stall recovered immediately.](intervention.png)

Only the cyclic remaining-work router met the [sustained feedback test](controls/feedback.csv), in all three repeats. The cold trigger left 0/96 timely answers in load sweeps two through four and the first slower recovery sweep. Delivery recovered to 20/96 and then 89/96. The guard rejected seven regular offers, all counted against delivery. The other 17 misses in its timely count came from late completions. This isolates the role of eviction in the serial workload. The batched experiment above measures the combined effects of copying, routing changes and concurrent service.

[Intervention groups](controls/groups.csv) · [Sweeps](controls/sweeps.csv) · [Per-worker totals including served triggers](controls/replicas.csv)

## Forecast checks and limits

The [Phase 12 forecast](../../benchmarks/replication_forecast.py) was frozen before launch. It also found no repeat that beat both baselines on both objectives. It predicted 28 proactive calls on the labeled ramps versus 32 observed. The table reports mean absolute errors over the nine labeled runs per policy. Delivery is in percentage points. The per-second error uses useful answers through drain.

| Policy | Delivery error | Rate error | p95 first-token error |
|---|---:|---:|---:|
| Round robin | 1.23 | 0.038 | 3.89 s |
| Fewest | 5.25 | 0.087 | 5.20 s |
| Least work | 4.01 | 0.068 | 3.97 s |
| Fixed owner | 5.86 | 0.131 | 7.13 s |
| Cache first | 4.63 | 0.109 | 3.42 s |
| Predicted | 4.63 | 0.072 | 4.10 s |
| Predicted + copy | 4.94 | 0.078 | 5.05 s |

The forecast underpredicted fixed ownership on the public replay by 15 timely answers across 81 offers. Interpolated service curves, whole-key estimates and a single modeled reusable prefix per offer limit interpretation. These results leave the [Phase 12 validation](../../results/2026-12-11-simulated-fleet/report.md) unchanged. [All signed errors](errors.csv) and [serial pilot errors](controls/errors.csv) use forecast minus measured.

All 18 paired cells restored from one invocation. The client disconnected during collection. Both workers independently finished successfully, and collection resumed from their original invocations. The private manifests covered 396 files. The reducer checked the frozen inputs, dispatch and completion order, per-token streams, both workers’ prompt sources, queue counters and cache resets. No batched requests were preempted. Every batched context position reconciled. The [batched scheduler logs](schedules.csv) omitted 57 final decode positions across 24 worker logs. The [serial logs](controls/schedules.csv) each lacked one final 32-token suffix. Checks used the recorded usage and independent counters, with no imputed log entries. Results cover one two-host pair, three seeds, this scaled ramp and one public window. Four replicas, direct KV transfer and other replication triggers remain untested here.

## Budget and cleanup

Both Oregon g6.2xlarge workers launched at 7:55 a.m. Pacific on December 13. Both remote commands finished at 10:17 a.m. The local connection failure delayed collection and left the workers idle for about 61 minutes before teardown began. At 11:26 a.m. we verified both terminations and the removal of both disks, schedules, timer policies and the temporary security group. The private archives remain available. Counting both workers at full price through verification gives an estimated **$7.08** for compute, disks and addresses, plus archive charges. Elapsed time was 3 hours 30 minutes 52 seconds within the approved four hours. See the [lifecycle and file checksums](provenance.json).
