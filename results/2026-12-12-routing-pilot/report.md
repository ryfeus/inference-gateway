# When a cold placement creates another miss

**CPU pilot using earlier L4 measurements.** In one simulated workload, a single cold placement started a chain of misses that outlasted the initial delay. The same placement had a much smaller effect when the requests arrived in shuffled order. The follow-up [two-worker experiment](../../plans/phase15-routing.md) measures the actual cache and queue behavior needed to test that prediction.

## When is waiting worthwhile?

Choose the worker that can deliver the next token earliest. Add its expected queue delay to the time to process the uncached part of the prompt. A warm host can absorb a queue up to the time it saves by reusing the prefix. For multi-token answers the estimate would also need remaining decode work if completion is the objective.

The [Phase 4 probes](../2026-12-09-l4-scheduling/calibration.csv) give the following differences between measured cold and warm first-token times. They include engine and client overhead.

| Class | Input | Reusable tokens | Queue time the warm host can absorb across two measurements |
|---|---:|---:|---:|
| Routing | 4,096 | 3,072 | 481–493 ms |
| Interactive | 8,192 | 6,144 | 1,070–1,159 ms |
| Offline | 8,192 | 4,096 | 762–790 ms |
| Background | 16,384 | 12,288 | 2,521–2,557 ms |

For example, given a one-second queue on the warm worker and an idle cold worker, the two 8K prompts favor **different destinations**. The interactive prompt benefits from waiting. The offline prompt benefits from moving.

Use one measurement to estimate each saving and score it against the other, then reverse them. In the [56 hypothetical queue comparisons](pilot-routing.csv), the estimated rule picked the faster option every time. Always taking the idle host lost 498 ms on average and always taking the warm host lost 805 ms. The artificial delays of 0, 250, 500, 1,000, 2,000, 3,000 and 4,000 ms happen to fall outside the observed crossover ranges. With only two service measurements and no uncertainty in the queue, this is a check of the arithmetic. It gives no estimate of how often a live router would pick correctly.

## Can one cold placement cause sustained overload?

Two simulated FIFO workers start with disjoint sets of 16 resident prefixes each. Each request has 1,024 reusable tokens, a 32-token suffix and one output. The [paired BF16 observations](../2026-12-11-l4-sglang/pressure-pairs.csv) give a median 46.38 ms on 95 full hits and 165.67 ms on 220 zero-hit offers. The model excludes partial hits. One pair arrives every 80 ms, so a worker can handle the warm load and falls behind under sustained misses. The objective is 150 ms from scheduled release.

The trigger is one extra request. The clean run sends it to its owner. The cold run sends it to the other worker once. The delay control occupies that same worker for the full cold time without changing the cache. A fourth run gives both workers room for one additional prefix and repeats the cold placement. Normal offers are identical across treatments.

### What happened after the trigger

These are **simulated** results for the remaining-time router in load sweeps three and four. Each cell pools 192 regular offers over three trials. Cyclic trials rotate the affected side and repeat the same relative order. These deterministic repetitions do not quantify uncertainty.

| Order and intervention | Repeated misses | Prompt tokens computed | On time |
|---|---:|---:|---:|
| Cyclic, clean | 0 | 6,144 | 192/192 |
| Cyclic, delay only | 0 | 6,144 | 192/192 |
| Cyclic, one cold placement | 120 | 129,024 | 0/192 |
| Cyclic, cold placement with spare space | 0 | 6,144 | 192/192 |
| Shuffled, clean | 0 | 6,144 | 192/192 |
| Shuffled, delay only | 0 | 6,144 | 192/192 |
| Shuffled, one cold placement | 6 | 12,288 | 177/192 |
| Shuffled, cold placement with spare space | 0 | 6,144 | 192/192 |

The cyclic case did **21 times** as much prompt work after the trigger. The new entry evicts the next needed prefix. Refilling that prefix displaces another. Queue growth makes other cold destinations look attractive to a router that only prices the current request. Capacity for one more prefix prevents the initial displacement. The whole-prefix eviction model makes this a deliberately difficult case.

**Late responses can also persist after the misses stop.** With fixed owner routing, the cyclic replay incurred its 48 misses in the first sweep across the three trials. It still delivered only 111/192 responses on time across sweeps three and four even though there were no more misses. That is a draining queue. The test needs both work and timeliness measurements.

### What helped

All four high-load sweeps, including rejections in the denominator, give the following [paired outcomes](pilot-sweeps.csv) after the forced placement.

| Router | Cyclic on time | Shuffled on time | Cyclic / shuffled rejected |
|---|---:|---:|---:|
| Fewest outstanding | 9/384 | 24/384 | 0 / 0 |
| Fixed warm owner | 207/384 | 356/384 | 0 / 0 |
| Estimated remaining time | 21/384 | 309/384 | 0 / 0 |
| Estimated time with admission control | 378/384 | 366/384 | 3 / 6 |

The admission rule rejects a projected deadline miss on a busy worker and lets an idle worker refill. Fewest outstanding also struggled in the clean control, so its losses cannot be attributed solely to the forced miss. The admission rule is a candidate for the live test. The model assumes perfect service estimates, no batching or retries and no interference from long decodes. A real engine may evict only some blocks, serve an incomplete prefix from cache, or experience service-time variation. These results do not establish live overload behavior.

[Inputs and checksums](pilot.json) · [CPU replay and live procedure](../../docs/phase15-routing.md) · [Main findings](../README.md)
