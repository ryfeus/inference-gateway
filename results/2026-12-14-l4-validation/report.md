# Phase 22 · Live checks on five Oregon L4s

**Keep reactive planning as the baseline.** Live measurements changed the simulated ranking of several alternatives. The forecast still missed the two-point adoption threshold on recurring demand and lost almost eight points when the peak arrived early. On the live gateway, a 100 ms spread in arrivals cut p95 added first-token time by 97% while median peak concurrency held at 24.

[Registered tests](../../plans/phase22-validation.md) · [Replay](../../docs/phase22-validation.md) · [Thresholds](gates.json) · [Source, cost and teardown](provenance.json)

![P95 decision prediction errors against the 20% target, paired first-token differences and forecast margins in two simulated demand scenarios](validation.png)

## Gateway timing depends on the arrival pattern

For the same 24 warm requests on two Qwen replicas, spreading arrivals over 100 ms cut the p95 extra wait for token one from **353.19 to 9.94 ms**. All three repeats improved, clearing the 25% reduction target. A 25 ms span left p95 at 346.52 ms. Each span had 36 matched waves and 864 paired requests. Every direct and forwarded stream met both class deadlines.

| Arrival span | Median added | P95 added | P99 added | P95 added by repeat | Matching token sequences |
|---|---:|---:|---:|---|---:|
| 0 ms | 7.15 ms | 353.19 ms | 389.09 ms | 350.63, 353.44, 357.48 ms | 843/864 |
| 25 ms | 4.48 ms | 346.52 ms | 385.88 ms | 345.49, 345.98, 348.17 ms | 845/864 |
| 100 ms | 1.83 ms | 9.94 ms | 39.84 ms | 9.54, 7.50, 11.04 ms | 859/864 |

Each difference uses the same ID, prompt, destination, cached head and scheduled release on both paths. With simultaneous arrivals, 196 callers waited over 100 ms longer through forwarding and 192 gained over 100 ms. The separate p95 latencies were 444.31 ms direct and 457.59 ms forwarded. Subtracting those two percentiles would hide the individual reversals. At 100 ms spacing, no paired difference exceeded 100 ms in either direction.

Median peak overlap stayed at 24 on both live paths for all spans. In the [CPU control](../2026-12-14-cpu-arrival-timing/report.md), peak overlap through the relay fell from 24 to ten. The live result shows a timing effect even at the same peak count. It includes changes in backend execution order. The test varied when requests arrived and provides no evidence for delaying ready work. The 24 requests in each wave share scheduling conditions. Treat waves as the units of replication. Greedy outputs sometimes differed despite matching token counts.

[Paired differences](paired.csv) · [Per-stream timings](streams.csv) · [Waves](waves.csv) · [Per-class delivery and worst gaps](delivery.csv) · [Pooled and repeat percentiles](timing.csv)

## Decision p95 is still hard to predict at simultaneous release

Three separate workers each replayed 24 FIFO ramps. Each host ran both workloads and all conditions, with one offset magnitude per host. We reused the cases and changed the schedule. Differences between offset magnitudes also include differences between hosts.

| Release of the 4K registration | Ramps | Phase 12 median p95 error | Calibrated median p95 error | Within 20% | Correct on time | Per second through drain |
|---|---:|---:|---:|---:|---:|---:|
| Early or late by 5, 15 or 30 ms | 36 | 21.58% | **2.99%** | 30/36 | 2,360/3,456 | 5.87 |
| Simultaneous | 18 | 40.26% | **29.56%** | 6/18 | 1,193/1,728 | 5.94 |

All three hosts passed the shifted test. Median calibrated errors were 8.07%, 2.78% and 3.08%. For simultaneous starts the medians were 28.40%, 18.51% and 34.51%. Even the shifted result included a 93.44% miss on late handoff, where the prediction was 882 ms against 456 ms observed. Giving the model the admission order after the fact brought the simultaneous median to 5.67%. That information is unavailable at forecast time.

The calibrated model passed both other targets in each group. Median goodput errors were 0.15% and 2.90%, and mean absolute attainment errors were 0.75 and 1.85 points. Charging the initial state fill reduced observed rates to 5.42/s and 5.47/s. Omitting the registration delivered 1,401/1,728 at 6.97/s through drain. All 6,912 offers count, including 657 rejections, 511 expiries, 12 timeouts and 288 withdrawals. The 5,444 completed choices matched the full-pass references. The maximum absolute probability change was 0.0134. Reference agreement is separate from label accuracy.

[Actual ramps, admission and service](decisions.csv) · [Predictions including common completions](predictions.csv) · [Host and pooled errors](validation.csv) · [Earlier single-worker result](../2026-12-11-l4-decision-tail/report.md)

## Cached bursts change capacity more than the planner expected

On one Qwen replica, the higher interactive load offered eight pairs one second apart. Fresh cache runs met **33/48** deadlines versus **12/48** predicted, a 43.75-point discrepancy. The immediate replay with cache retained met **46/48**, improving delivery on all three hosts. The smaller burst was within the original ten-point tolerance.

| Pairs per burst | Phase 18 prediction | After reset | Immediate reuse | After reset per second | Reuse per second |
|---|---:|---:|---:|---:|---:|
| Four | 22/24 | 24/24 | 24/24 | 0.251 | 0.288 |
| Eight | 12/48 | 33/48 | 46/48 | 0.227 | 0.384 |

At higher load, routing improved from 15 to 22 of 24 on time, and interactive generation from 18 to 24 of 24. A reset still allowed sharing within each burst. The two conditions served 86,016 and 283,088 cached prompt tokens out of 294,912. Immediate reuse always came second and repeated the exact inputs. Treat it as a high-reuse case that may include other warm-up benefits. Generation success checks stream length and both deadlines. These synthetic prompts have no semantic quality label.

With local images and weights, stopping an idle Decider and starting Qwen took 181–215 seconds. Switching back took 18–30 seconds. Initial staging took 401–430 seconds for Decider and 359–387 seconds for Qwen. The clock for a move ends at the first healthy response. The slowest move rounded up to one 15-minute planning interval, half the assumed delay. Draining a busy host, downloading weights, restoring state and the first inference could add time.

[Move clocks](moves.csv) · [Capacity by worker](capacity.csv) · [Every generation](generation.csv)

## Simulated policy rankings after replacing measured inputs

We first reproduced all 42 original scores for these two demand scenarios. We then varied the move delay and only the two measured interactive service levels. Training values, other tiers, multi-worker service, split stages and demand stayed fixed. The full comparison covers seven policies, three days per scenario and four input variants, or 168 simulated policy-days. Each entry is the median paired difference in weighted on-time delivery, in percentage points.

| Forecast minus reactive | Recurring demand | Peak six hours early |
|---|---:|---:|
| Original assumptions | +1.52 | −9.21 |
| Measured delay only | +1.08 | −7.93 |
| Measured delay and reset bursts | +1.67 | −7.93 |
| Measured delay and retained bursts | +1.76 | −7.93 |

The adoption rule required at least two of three days to beat both the static and reactive controls by two points, with at most two points of pooled loss for either protected tier. The retained variant cleared the daily gain on one recurring day and zero early-peak days.

With recurring demand, forecasting remained the best policy without future information. Under the retained inputs, forecasting tiers alone moved from fifth to third and fixed model counts slipped from third to fifth, including the oracle in the ranking. On the early peak, reactive planning stayed first among policies without future information. No variant passed the gain and protected-tier criteria. These days still use eight simulated workers and synthetic demand. The results leave the [Phase 18E switching tests](../2026-12-14-simulated-tier-errors/report.md) unchanged.

[Rankings and thresholds](policies.csv) · [Policy days and class counts](policy-days.csv) · [Original fleet assumptions](../2026-12-12-simulated-planning/report.md)

## Execution and cost

Oregon capacity shortages staggered the five launches. Both gateway hosts ran together. Three independent hosts each handled one decision offset, both model moves and a matched capacity repeat. The original four-hour window included retries. All five completed within it. Source snapshots and 309 worker files passed checksum verification. The second offline replay reproduced all 13 CSVs and both sets of threshold results byte for byte.

Four workers stopped after their evidence was verified. Terraform removed all 21 temporary resources, including the last running worker. EC2 confirmed that all five instances terminated. No trial disks, schedules, timer policies or temporary security group remained. The conservative estimate through observed stop and teardown is **$3.46** for compute, IPv4 and disk plus private archive charges. See the [cost calculation and lifecycle record](provenance.json).
