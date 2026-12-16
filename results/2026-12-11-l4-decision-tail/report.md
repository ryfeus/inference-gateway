# Phase 13 · Why the simulator underestimated decision p95

[Experiment contract](../../plans/phase13-decision-tail.md) · [Replay guide](../../docs/phase13-decision-tail.md) · [Provenance](provenance.json)

**Queue order changed which answers counted toward p95.** The original simulation filled a 12-place FIFO queue in a fixed order at simultaneous arrivals. On the L4, a few urgent questions could dispatch before a long registration, freeing slots for slower regular questions. In handoff, admitting one more of those slow answers was enough to move p95 from roughly 450 to 840 ms. In verification, the simulator also combined questions that the scheduler had to run separately.

A prediction using exact state lengths, compatible priorities, a pending deadline and isolated L4 costs passed the shifted-release test with **7.04% median p95 error**. The original simulator also passed on those schedules. Simultaneous releases remained difficult, with **53.63% median error** for the updated prediction. Keep the old error record and avoid using a single deterministic latency estimate to size a fleet.

![Three live p95 measurements for each timing treatment alongside the original and calibrated predictions. Simultaneous handoff is far above both predictions.](decision-tail.png)

## Reconstructing the original miss

The [Phase 12 holdouts](../2026-12-11-simulated-fleet/holdouts.csv) reproduce exactly at the published precision. Both systems measure latency from scheduled release, including queue time. The middle columns below use every completed decision. The last column takes each p95 again using only offers completed by **both** systems.

| Original FIFO trial | Completed live / simulated | p95 live / simulated | Shared completions | Shared p95 live / simulated |
|---|---:|---:|---:|---:|
| Handoff 1 | 76 / 71 | 825 / 242 ms | 69 | 478 / 242 ms |
| Handoff 2 | 72 / 71 | 868 / 242 ms | 66 | 451 / 242 ms |
| Verification 1 | 71 / 71 | 342 / 241 ms | 71 | 342 / 241 ms |
| Verification 2 | 71 / 71 | 343 / 241 ms | 71 | 343 / 241 ms |

**Handoff crossed a rank boundary.** With 76 completions, nearest-rank p95 is number 73, the fourth slowest. Four regular escalation requests completed above 500 ms and within their 1,000 ms budget. The simulator rejected two of them, `digest-escalation` and `partner-escalation`. It still predicted two long completions at 822 and 886 ms. Those two fell above the reported p95. Restricting both populations to shared completions reduced the first gap from 583 to 236 ms and the second from 626 to 209 ms. That is a descriptive change of population. It does not isolate an independent causal effect.

Why did the lists differ? The simulator processes the 4K registration first at 6,100 ms. In the [original offers](../2026-12-11-l4-decision-scheduling/offers.csv) five and four completed peak questions dispatched before it. That freed queue slots and delayed the non-preemptive registration by about 126 ms. In the first run the 4K and following 2K encodes took 614 and 265 ms. The request at p95 spent 751 ms waiting, 72 ms in service and about 2 ms in release and return overhead. The second run's p95 request spent 810 ms waiting and 58 ms in service.

**Verification had the same completions.** All 96 statuses matched in each repeat. In the recovery wave beginning at 8,400 ms, the simulator treated eight questions as four pairs. It combined different priorities and treated different lengths as compatible. The live scheduler executed eight separate batches in each repeat. In the first repeat, `retention-tool` waited 289 ms and took 51 ms in service. Phase 12 predicted 84 ms waiting and 54 ms in service for that same request. The simulated p95 belonged to another request.

[Original ranks and intersections](historical.csv) · [384 paired historical decisions](historical-pairs.csv)

## Changing when the 4K registration arrives

One Oregon L4 ran 24 in-process ramps with the same pinned Decider build and real FIFO scheduler. Each ramp offered 96 decisions across four agents, two immutable handoff states or 12 evolving verification states. Only the peak 4K registration moved. There were three repeats per condition. The model and [timing test](../../plans/phase13-decision-tail.md) were frozen before launch. These are new release schedules on reused cases.

The table pools three repeats per row. The range is the smallest and largest **individual** p95. Goodput is correct on-time decisions per elapsed second through drain. The last column adds the initial working-set fill to elapsed time. Each row includes all cold work during the ramp.

| Working set | Release | Completed | Pooled p95 | Repeat p95 range | Correct on time | Goodput | With fill |
|---|---|---:|---:|---:|---:|---:|---:|
| Handoff | 15 ms early | 213 | 264 ms | 256–264 ms | 183/288 | 5.47/s | 5.35/s |
| Handoff | Simultaneous | 226 | 788 ms | 788–847 ms | 194/288 | 5.80/s | 5.67/s |
| Handoff | 15 ms late | 223 | 489 ms | 454–839 ms | 192/288 | 5.73/s | 5.61/s |
| Handoff | Omitted | 259 | 428 ms | 417–464 ms | 224/288 | 6.69/s | 6.55/s |
| Verification | 15 ms early | 213 | 324 ms | 319–334 ms | 204/288 | 6.09/s | 5.33/s |
| Verification | Simultaneous | 217 | 474 ms | 332–486 ms | 208/288 | 6.21/s | 5.44/s |
| Verification | 15 ms late | 219 | 493 ms | 477–497 ms | 210/288 | 6.27/s | 5.49/s |
| Verification | Omitted | 255 | 521 ms | 508–521 ms | 246/288 | 7.34/s | 6.40/s |

Starting the encode early put it ahead of all peak questions in six of six runs. The L4 spent a median 595 ms on that encode across the 18 ramps that included it. The early conditions rejected 36 questions per working set and lost the last 1K peak registration every time. Their short completed p95 came with lower attainment. Omitting the 4K registration raised verification attainment to 85.4% while increasing the pooled p95 to 521 ms.

Pooling obscures the late handoff result. Two individual p95s were 799 and 839 ms, the third was 454 ms. Only 11 of 223 pooled completions exceeded 500 ms. Rank 212 needs 12 to cross that boundary.

[Trial ranks, queue and service](runs.csv) · [Pooled measurements](pooled.csv) · [All offers and dispatch times](observations.csv)

## One remaining slot

A post-hoc [ordering check](admission.csv) isolates the two partner requests due for release at 6,360 ms in the late handoff trials. Replay the recorded timing, then exchange just those two arrival timestamps in simulation. Every other input stays fixed. A rejected request has no enqueue timestamp, so its measured call start approximates arrival.

| Repeat | Pending before pair | Live outcome | Live p95 | Replay | Swapped replay |
|---|---:|---|---:|---:|---:|
| 1 | 10 | Both admitted, tool expired | 799 ms | 739 ms | 739 ms |
| 2 | 11 | Escalation completed, tool rejected | 839 ms | 788 ms | 424 ms |
| 3 | 11 | Tool expired, escalation rejected | 454 ms | 424 ms | 787 ms |

When there was one slot left, the arrivals were about 0.04 ms apart. Giving the slot to the escalation increased the count of completed decisions above 500 ms from three to four in both simulations. With two slots free the swap had no effect. This checks the mechanism inside the model. We did not force sub-millisecond order on the GPU.

## Frozen holdout test

The 12 early and late trials determine acceptance. The first two percentage errors are median absolute relative errors per trial. Attainment uses mean absolute percentage-point error. The [thresholds](../../plans/phase13-decision-tail.md) were 20%, 20% and 10 points respectively. Each row adds a change to the preceding one.

| Prediction | p95 error | Worst p95 error | Within 20% | Goodput error | Attainment error |
|---|---:|---:|---:|---:|---:|
| Original Phase 12 | 8.22% | 43.53% | 7/12 | 0.13% | 0.78 pp |
| Match priority and width cap | 14.14% | 42.22% | 7/12 | 0.13% | 0.52 pp |
| Match rendered lengths | 14.14% | 42.22% | 7/12 | 0.13% | 1.56 pp |
| Apply pending cutoff | 5.54% | 42.22% | 10/12 | 0.13% | 0.52 pp |
| **Calibrated prediction** | **7.04%** | **49.70%** | **10/12** | **0.13%** | **0.78 pp** |
| Recorded arrival times, diagnostic only | 6.31% | 16.76% | 12/12 | 1.54% | 1.04 pp |

- Verification improved from 17.07% to 3.48% median p95 error. With early registration, replacing proxy lengths raised the priority-matched prediction from 241 to 320 ms against 319–334 ms live. With late registration, applying the 52.33 ms queue margin changed the predicted p95 from 320 to 498 ms against 477–497 ms live.
- Handoff regressed from 8.22% to 13.57%. The calibrated prediction of 422 ms missed two late trials by 47.22% and 49.70%. The three simultaneous handoff trials reached 788–847 ms against a prediction of 228 ms. Across all six simultaneous controls, conditioning on observed arrivals cut the median error from 53.63% to 6.45% but still missed one by 46.53%. Those timestamps are unavailable to a forecast.
- Holding the actual groups fixed, isolated calibration lowered median absolute service error on 155 cold registrations from 15.28 to 5.41 ms. It increased the error on 1,128 query batches from 2.18 to 4.40 ms. Three batches had width five, beyond the isolated width-four probes. The best median in the table came before replacing the service costs. We kept the declared primary prediction.

[Validation by condition](validation.csv) · [144 matched simulations](comparisons.csv) · [Paired request outcomes](pairs.csv) · [Observed batch costs](batches.csv) · [Calibration inputs](controls.json)

## Correctness and limits

The worker completed 1,825 of 2,304 questions, rejected 213, expired 166 before dispatch, recorded 96 withdrawals and timed out four. All 1,825 choices matched fresh full passes. Of those answers, 1,661 were correct and on time, or **72.1% of offers and 6.20/s** across the 24 ramps. Median initial fill was 248 ms for handoff and 1,593 ms for verification. Including all fills reduced aggregate goodput to 5.73/s. There were 1,719 changed probability vectors, with maximum absolute candidate shift 0.0134. Twelve abandoned questions consumed batch capacity. The worker completed 155 of 162 cold registrations and drained with no remaining leases or out-of-memory events.

Three repeats per cell on one device give a limited view of arrival jitter. The simulator still uses a fixed correctness mask and synthetic service probes. The trials exclude HTTP, transfers between workers and model switching. A useful next test would predict a range of latency and attainment using arrival jitter learned on separate traces, then measure its coverage on new simultaneous releases. No fleet placement or production scheduling policy changed.
