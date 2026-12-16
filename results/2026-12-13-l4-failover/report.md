# Phase 19 · When does switching replicas help?

[Registered trial](../../plans/phase19-failover.md#frozen-trial) · [Replay instructions](../../docs/phase19-failover.md) · [Archive and cleanup record](provenance.json)

**Switch after a proven refusal when the primary queue is deep and the fallback is idle.** With five requests ahead on the primary, both warm and cold fallback recovered 18/18 targets on time on the idle replica. Waiting recovered none. With a busy fallback, a cold 8K prefix missed all 18 target deadlines and delayed 270 other answers past their deadlines.

These are results from two Oregon NVIDIA L4s running independent BF16 Qwen3-4B-Instruct-2507 replicas. Both models were loaded. Warmth refers to the target prefix in the fallback’s GPU cache. The driver used a serial queue on each host. The ordinary gateway still sends each POST at most once.

## Which requests benefited?

The table pools three repeats of saturation, a 429 refusal and a 503 refusal at the driver’s admission boundary. Each occurred before submission. Policies saw identical arrivals and prompts. Routing requests needed a first token within 5 seconds and a complete stream within 10 seconds of scheduled release. Background blockers had 30 and 100 seconds. All delivered streams had the correct access letter and output length. Rejections and late answers count against delivery.

| Policy | Target / 72 | Existing fallback / 1,296 | All timely / 1,728 | Timely per second |
|---|---:|---:|---:|---:|
| Reject | 0 | 1,296 | 1,656 | 4.048 |
| Wait and retry once | 36 | 1,296 | 1,692 | 4.069 |
| Warm fallback | 72 | 1,296 | **1,728** | **4.089** |
| Cold fallback | 54 | 990 | 1,404 | 2.911 |

Counts were identical across repeats. Warm and cold fallback had 72 full hits and zero full hits respectively on the redirected targets. Warm fallback had the highest overall useful rate, narrowly ahead of waiting, and met 36 more target deadlines. Preloading the whole fallback working set took a median 2.95 seconds for the warm policy, outside the measured interval. The other policies primed a same-size stand-in. There was no cross-host KV transfer.

![Median time to first token for the target and total timely throughput across eight queue and prefix configurations](failover.png)

The [registered test](comparisons.csv) required more timely targets, a higher total useful rate and no loss of timely existing fallback answers against **both** rejection and waiting within the same repeat. Each condition needed at least two of three repeats.

- **Five ahead, idle fallback.** Both fallback policies passed all six combinations of length and refusal type, each in three repeats. Warm and cold delivered 432/432 at 4.385/s and 4.384/s. Waiting delivered 414 at 3.933/s, rejection 414 at 4.202/s. The primary was still busy after the one-second backoff and jitter. The median first token after waiting arrived at 5.18 seconds.
- **One ahead.** Waiting met all 36 target deadlines. An idle warm fallback cut median first-token time from 1.09 seconds to 57 ms but could only tie that count. With four blockers on the fallback, waiting returned the first token in 1.08 seconds versus 4.16 seconds warm. Waiting also had the higher useful rate, 3.676/s versus 3.476/s.
- **Five ahead, busy fallback.** Warm redirection recovered all 18 targets and preserved the existing callers. The slower drain reduced the overall rate to 4.056/s versus 4.137/s for waiting and 4.137/s for rejection. Neither fallback policy passed. For the deep queue, the median time from the target’s release until the initial primary work cleared was 5.51 seconds with waiting and 5.14 seconds with warm fallback.

Compared with healthy service on the primary, warm redirection saved a median 5.13 seconds to first token with five ahead and an idle fallback. It added 3.13 seconds with one ahead and a busy fallback. Across the 72 warm redirects, the fallback attempt began a median 0.62 ms after scheduled release, before waiting in the fallback queue.

## What happened to unrelated traffic?

The fallback had 16K of prefix capacity and four blockers when busy. After a refusal the 8K target had about 891 ms of first-token budget left at actual submission. With a full hit its median first token arrived at 4.17 seconds. With no hit it arrived at 5.71 seconds. The latter stream still finished in a median 6.05 seconds.

| Busy fallback | Timely targets / 18 | Timely existing / 360 | Median final drain after last release |
|---|---:|---:|---:|
| 1K warm | 18 | 360 | 2.83 s |
| 1K cold | 18 | 324 | 3.49 s |
| 8K warm | 18 | 360 | 2.88 s |
| 8K cold | 0 | 90 | 4.95 s |

![Median first-token latency for two sweeps of eight unrelated records on a busy fallback](recovery.png)

The cold 8K run missed every deadline in the first unrelated sweep. In the return sweep **all 144 requests had full hits, but only 18 arrived on time**. Only the eighth request in each return sweep met its deadline. The queue outlasted the cache misses. Across both prefix lengths and loads, cold fallback had 432 follow-on misses and 12,096 inferred full-block evictions. The audit checked the eviction estimate against block lifetime counters after accounting for recycled tail blocks. Both hosts together computed 829,440 prompt tokens with cold fallback versus 55,296 with warm fallback.

Across the refusal tests, warm fallback delivered 1,368/1,368 routing answers at 3.237/s and cold delivered 1,044 at 2.164/s. All policies delivered 360/360 background requests, at 0.852/s warm and 0.746/s cold. Each class uses the full time through drain.

[Group timings and differences from healthy service](groups.csv) · [Per-class and role distributions](delivery.csv) · [Cache work and both queues](workers.csv) · [Unrelated sweeps](timeline.csv)

## Termination, timeout and safe retry

In three separate 8K trials the primary serving container exited after drain. A failed health GET preceded any generation POST. Both fallbacks recovered all three targets on the idle host. The warm policy delivered 51/51 overall at 4.049/s, beating both controls in all repeats. Cold also delivered 51/51 but fell to 3.149/s. Rejection and another health probe each delivered 48/51 at about 3.81/s.

Healthy service met 48/96 target deadlines, all with one blocker. In the slow-response control the adapter held back 96 completed streams until the original timeout. All returned 504. The workers spent 3,072 computed input and 960 generated tokens on these discarded responses. None was retried.

Across **11,724 logical offers** there were 11,949 admission attempts and 11,646 model submissions, with zero duplicate submissions. The driver permitted one alternative only for synthetic targets when it could prove no prior submission and no caller commitment. A remote status or lost connection cannot establish this. CPU tests cover cancellation, partial streams, ambiguous errors and the deadline across attempts. The experiment does not establish safe replay after an in-flight crash or on a managed provider.

Both archives passed all 537 file checksums. The [schedule audit](schedules.csv) checked 119,928 logged iterations including priming and warm-up. Each of the 12 logs lacked its last two decode positions. The independent counters and stream usage reconciled. No preemptions were recorded. Results apply to the tested queue depths, fixed cache size, serial dispatch and controlled synthetic arrivals.

## Cost and cleanup

Both Oregon `g6.2xlarge` workers terminated within 1 hour 44 minutes of launch. The [cleanup audit](provenance.json) found no remaining trial disks, temporary security group, cutoff schedules or timer policies. Compute, disks and IPv4 through verification cost an estimated **$3.48** against the four-hour estimate of $8.06. Private archives were retained and are billed separately.
