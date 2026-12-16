# Inference lab findings

**Count how many useful responses reach the caller on time, then measure the cost of delivering them.** In the [overload replay](2026-12-10-l4-overload/report.md), the server that finished all 108 requests met both deadlines only 29 times. Limiting outstanding work to 49,152 tokens admitted 52 requests and delivered all 52 on time. The other 56 still count against the policy. A different traffic mix needs its own budget test.

This report collects the main findings across [the course](../README.md). Each linked experiment has its own workloads, clocks and denominator. The single-GPU experiments used an NVIDIA L4 through Phase 24 and an L40S in Phase 26. Phases 12 and 18 through 18E simulated a fleet. [Phase 14](2026-12-12-l4-disaggregation/report.md) tested two physical L4s. Phases 15 and 16 shared a second pair. Phases 17B and 19–21 each ran on a separate pair.

The [Phase 22 hardware checks](2026-12-14-l4-validation/report.md) found that 100 ms of arrival spread cut the p95 extra wait from forwarding by 97% at the same median peak overlap. Simultaneous decision releases still exceeded the prediction error target. Measured model switches and cache reuse changed some simulated rankings but left reactive planning ahead when demand arrived early.

[Phase 23 continuous batching](2026-12-14-l4-batching/report.md) confirmed that hot prefixes can still miss first-token deadlines and that a wrong placement can keep causing misses. The busy spare penalty disappeared at the tested load. [Teardown](2026-12-14-l4-batching/provenance.json)

[Phase 24 unit costs](2026-12-14-cost/report.md) show that the token cap reduced Phase 5 compute per timely stream by 58.3%, from $0.01473 to $0.00615. This includes the time to drain every admitted request.

[Phase 26 on Qwen3-30B-A3B FP8 and an L40S](2026-12-15-l40s-scale/report.md) confirmed all three single-GPU effects. A 2,048-token budget cut active p95 gaps from 427 to 152 ms and raised new arrivals’ p95 first-token time by 23.5%. GPU hits beat host restores, which beat recomputation at 4K through 32K. Scaling the cap to 46,512 tokens raised timely delivery from 44 to 57 out of 108. The original cap delivered 52, with more timely output tokens. [Ratios on both machines](2026-12-15-l40s-scale/scale.png) · [Teardown](2026-12-15-l40s-scale/provenance.json)

## Experiment directory

For each experiment, follow the report to its measurements and the procedure to its inputs. Each lesson can be completed locally. Live studies require fresh collection to reproduce from raw events. Some also include portable reductions.

| Lab | Phase | Evidence | Report | Procedure |
|---|---|---|---|---|
| [01](../labs/01-goodput.md) | 1 | 1 L4 | [Baseline throughput and first-token latency](2026-12-09-l4/report.md) | [Guide](../docs/replay.md) |
| [01](../labs/01-goodput.md) | 5 | 1 L4 | [Admission, deadlines and recovery](2026-12-10-l4-overload/report.md) | [Guide](../docs/phase5-overload.md) |
| [02](../labs/02-memory.md) | 2 | 1 L4 | [Reusing the same prompt](2026-12-09-l4-prefix-cache/report.md) | [Guide](../docs/phase2-prefix-cache.md) |
| [02](../labs/02-memory.md) | 2B | 1 L4 | [What happens when the cache fills](2026-12-11-l4-cache-pressure/report.md) | [Guide](../docs/phase2b-cache-pressure.md) |
| [02](../labs/02-memory.md) | 3 | 1 L4 | [Long prompts during active decode](2026-12-09-l4-prefill/report.md) | [Guide](../docs/phase3-prefill-contention.md) |
| [02](../labs/02-memory.md) | 6 | 1 L4 | [Knowledge storage and answer quality](2026-12-10-l4-knowledge/report.md) | [Guide](../docs/phase6-knowledge-caching.md) |
| [03](../labs/03-scheduling.md) | 4 | 1 L4 | [Latency and starvation by class](2026-12-09-l4-scheduling/report.md) | [Guide](../docs/phase4-scheduling.md) |
| [03](../labs/03-scheduling.md) | 7 | 1 L4 | [Choosing a typed action](2026-12-10-l4-decisions/report.md) | [Guide](../docs/phase7-decisions.md) |
| [03](../labs/03-scheduling.md) | 8 | 1 L4 | [Paying for state registration](2026-12-10-l4-state-reuse/report.md) | [Guide](../docs/phase8-state-reuse.md) |
| [03](../labs/03-scheduling.md) | 8.5 | 1 L4 | [Context selection](2026-12-11-l4-decision-context/report.md) | [Guide](../docs/replay.md#phase-85-decision-context-replay) |
| [03](../labs/03-scheduling.md) | 8.6 | 1 L4 | [Admission under urgent load](2026-12-11-l4-decision-scheduling/report.md) | [Guide](../docs/replay.md#phase-86-decision-scheduling-and-overload) |
| [04](../labs/04-context.md) | 9A | 1 L4 | [Generative decision baselines](2026-12-11-l4-generative-decisions/report.md) | [Guide](../docs/replay.md#phase-9a-generative-decision-replay) |
| [04](../labs/04-context.md) | 9B | 1 L4 | [Caching candidate encodings](2026-12-11-l4-candidate-reuse/report.md) | [Guide](../docs/replay.md#phase-9b-candidate-reuse) |
| [04](../labs/04-context.md) | 9C | 1 L4 | [Constructed agent workflows](2026-12-11-l4-trace-replay/report.md) | [Guide](../docs/replay.md#phase-9c-realistic-agent-trace-replay) |
| [05](../labs/05-contracts.md) | 10 | 1 L4 | [SGLang and vLLM](2026-12-11-l4-sglang/report.md) | [Guide](../docs/phase10-sglang.md) |
| [05](../labs/05-contracts.md) | 11 | 1 L4 | [Direct and gateway decisions](2026-12-11-l4-unified-gateway/report.md) | [Guide](../docs/phase11-gateway.md) |
| [05](../labs/05-contracts.md) | 16 | CPU replay | [Request translation and legal continuations](2026-12-12-engine-contract/report.md) | [Guide](../docs/phase16-engine-contract.md) |
| [05](../labs/05-contracts.md) | 16 | 2 L4s | [Generation contracts on two engines](2026-12-12-l4-engine-contract/report.md) | [Guide](../docs/phase16-engine-contract.md) |
| [06](../labs/06-simulation.md) | 12 | Simulation | [Placement across simulated workers](2026-12-11-simulated-fleet/report.md) | [Guide](../docs/phase12-simulation.md) |
| [06](../labs/06-simulation.md) | 13 | 1 L4 | [Errors in decision latency forecasts](2026-12-11-l4-decision-tail/report.md) | [Guide](../docs/phase13-decision-tail.md) |
| [06](../labs/06-simulation.md) | 18 | Simulation | [When to move a worker](2026-12-12-simulated-planning/report.md) | [Guide](../docs/phase18-fleet-planning.md) |
| [06](../labs/06-simulation.md) | 18B | Simulation | [Switching to reactive planning](2026-12-12-simulated-hybrid/report.md) | [Guide](../docs/phase18b-hybrid.md) |
| [06](../labs/06-simulation.md) | 18C | Simulation | [Limiting unnecessary switches](2026-12-12-simulated-switching/report.md) | [Guide](../docs/phase18c-switching.md) |
| [06](../labs/06-simulation.md) | 18D | Simulation | [Detecting sustained shifts](2026-12-12-simulated-persistent/report.md) | [Guide](../docs/phase18d-persistent.md) |
| [06](../labs/06-simulation.md) | 18E | Simulation | [Forecast errors by tier](2026-12-14-simulated-tier-errors/report.md) | [Guide](../docs/phase18e-tier-errors.md) |
| [07](../labs/07-placement.md) | 14 | 2 L4s | [Moving prefill off the decode worker](2026-12-12-l4-disaggregation/report.md) | [Guide](../docs/phase14-disaggregation.md) |
| [07](../labs/07-placement.md) | 15 | Simulation | [Predicting cache feedback](2026-12-12-routing-pilot/report.md) | [Guide](../docs/phase15-routing.md) |
| [07](../labs/07-placement.md) | 15 | 2 L4s | [Routing under cache pressure](2026-12-12-l4-routing/report.md) | [Guide](../docs/phase15-routing.md) |
| [07](../labs/07-placement.md) | 17A | 1 L4 | [Keeping a prefix resident](2026-12-13-l4-residency/report.md) | [Guide](../docs/phase17a-residency.md) |
| [07](../labs/07-placement.md) | 17B | 2 L4s | [Paying for a second copy](2026-12-13-l4-replication/report.md) | [Guide](../docs/phase17b-replication.md) |
| [08](../labs/08-recovery.md) | 19 | 2 L4s | [Failover after a refusal](2026-12-13-l4-failover/report.md) | [Guide](../docs/phase19-failover.md) |
| [08](../labs/08-recovery.md) | 20 | 2 L4s | [Prefill budgets by tier](2026-12-13-l4-tier-budgets/report.md) | [Guide](../docs/phase20-tier-budgets.md) |
| [08](../labs/08-recovery.md) | 21 | 2 L4s | [Forwarding and admission overhead](2026-12-14-l4-gateway-overhead/report.md) | [Guide](../docs/phase21-gateway-overhead.md) |
| [08](../labs/08-recovery.md) | 21 | Loopback | [Arrival timing with fixed responders](2026-12-14-cpu-arrival-timing/report.md) | [Guide](../docs/phase21-arrival-timing.md) |
| [09](../labs/09-batching.md) | 22 | 5 L4s | [Checking predictions against five hosts](2026-12-14-l4-validation/report.md) | [Guide](../docs/phase22-validation.md) |
| [09](../labs/09-batching.md) | 22 | Simulation | [Recalibrating the simulator](2026-12-14-simulated-l4/report.md) | [Guide](2026-12-14-simulated-l4/report.md#run-it-locally) |
| [09](../labs/09-batching.md) | 23 | 2 L4s | [Continuous batching under pressure](2026-12-14-l4-batching/report.md) | [Guide](../docs/phase23-batching.md) |
| [10](../labs/10-economics.md) | 24 | Derived | [Unit costs across nine experiments](2026-12-14-cost/report.md) | [Guide](../docs/phase24-cost.md) |
| [10](../labs/10-economics.md) | 26 | 1 L40S | [Scaling to a larger checkpoint](2026-12-15-l40s-scale/report.md) | [Guide](../docs/phase26-scale.md) |

## What to measure

| Decision | Evidence from the lab | Operational implication |
|---|---|---|
| How much work should enter the engine? | [Batching](2026-12-09-l4/report.md) raised throughput from 29.6 to 355.2 output tokens/s for 112-token inputs as concurrency rose from 1 to 16. [Overload](2026-12-10-l4-overload/report.md) then exposed requests completing too late to be useful. | Track offers, rejections, first tokens and completions from scheduled arrival. Include the time to drain the queue. |
| Which requests should go first? | [Native priority](2026-12-09-l4-scheduling/report.md) cut routing p95 time to first token from 189.1 to 4.8 s. All 18 offline requests waited over 30 s. | Set a target for each class and check starvation under sustained overload. |
| How much latency does a gateway add? | [Phase 21](2026-12-14-l4-gateway-overhead/report.md) measured a 1.31 ms median for one warm stream through forwarding. At 24, the median was 11.70 ms and the paired p95 was 338 ms. Capping active work at eight cut timely delivery from 144/144 to 24/144 in bursts. | Compare matched requests before taking percentiles. Score all offers separately when a policy changes admission. |
| Should service tiers use different prefill budgets? | [Phase 20](2026-12-13-l4-tier-budgets/report.md) recorded 33 ties and three losses in timely batch counts with split budgets. When demand shifted, borrowing with equal budgets doubled timely second-wave responses from 15/54 to 30/54. | Compare placement at equal budgets first. Report both worst gaps and p95. |
| When does reuse pay? | With a [32K shared prefix](2026-12-09-l4-prefix-cache/report.md), median first token took 99 ms from GPU cache, 471 ms from host RAM and 10.72 s after eviction with native recomputation. | Look at the expected work on each candidate host, including queue time, prefix residency and transfer. |
| What if the working set grows? | At 24 active prefixes, [FP8 KV](2026-12-11-l4-cache-pressure/report.md) met 82/99 deadlines versus 36/99 for BF16. On the entire 360-offer trace, [SGLang HiCache](2026-12-11-l4-sglang/report.md) met 290, SGLang GPU-only 96 and vLLM BF16 140. | Test host memory at the point where prefixes start spilling. Keep cold misses in the denominator. |
| Does making a second copy help? | [Phase 17B](2026-12-13-l4-replication/report.md) delivered 230/324 correct answers on time with 32 proactive prefills versus 238/324 without them. Cache first delivered 249/324. | Check both delivery and rate. Count the extra work and verify that a policy actually made copies. |
| When should a refused request switch replicas? | With five ahead, a busy cold 8K fallback delivered 0/9 targets and 45/180 other answers under [FIFO](2026-12-13-l4-failover/report.md). Under [batching](2026-12-14-l4-batching/report.md), both waiting and the cold fallback delivered 9/9 and 180/180. | Require proof that the first attempt did no work. Compare deadlines and first-token delay against waiting at the same load. |
| Does keeping a prefix resident meet its deadline? | Refresh and a GPU hold each retained nine hot prefixes under [FIFO](2026-12-13-l4-residency/report.md) and [batching](2026-12-14-l4-batching/report.md). All nine first returns missed five seconds in every case. | Separate the client wait from the scheduler wait. Score useful delivery separately from hits. |
| Can an application rearrange cached knowledge? | [Resident packs](2026-12-10-l4-knowledge/report.md) cut Qwen3 median first-token time from 217 to 85 ms. Reordering separately encoded documents changed 33/72 greedy outputs relative to joint encoding. | Reuse stable prefixes at their original positions. Validate answers whenever context construction changes. |

**Report actual overlap alongside the wave size.** The [Phase 21 local follow-up](2026-12-14-cpu-arrival-timing/report.md) measured 24 requests per wave with fixed replies. Spreading arrivals over 100 ms lowered the median peak through the relay from 24 to ten and p95 added first-token time from 102.65 to 15.74 ms. With that spread, one wave accounted for 17 of 18 delays above 100 ms.

## Protect active streams and measure the next token

In the [one-GPU burst](2026-12-09-l4-prefill/report.md), four long prompts interrupted four ongoing responses. A 2,048-token scheduling budget cut the p95 gap from 1,602 to 463.5 ms while incoming first-token time stayed near 6.2 s. A 512-token budget cut the gap to 158 ms and pushed incoming first-token time to 8.59 s. The right setting depends on which delay the application can tolerate.

In the [two-GPU comparison](2026-12-12-l4-disaggregation/report.md), the FP8 split reduced the p95 gap for existing streams from 458 to 35 ms. The new arrivals then waited 4.63 s between their first two tokens at p95, versus 40 ms with two full replicas. FP8 passed the original criteria at 91.7% of the replicas’ useful throughput. BF16 retained 63.9%. **Keep both replicas for this interactive workload.** When the shared prefix was primed, replicas held the existing gap near 57 ms and completed the new responses in 1.40 s at p95.

## Choose the decision representation before the serving policy

1. **Start with the evidence the answer requires.** [Decider](2026-12-10-l4-decisions/report.md) answered 58/60 short agent decisions correctly versus 47/60 for constrained Qwen3. On a different workload where every correction superseded prior evidence, [latest-update summaries](2026-12-11-l4-decision-context/report.md) gave Decider 46/48 correct on time versus 30/48 for fresh history. [Qwen3.5](2026-12-11-l4-generative-decisions/report.md) reached 48/48 on summaries with zero prefix hits. Those summaries can discard essential evidence in cumulative tasks.
2. **Charge for registration and updates.** [At 16K tokens](2026-12-10-l4-state-reuse/report.md), registering a state took 4.73 s and answering 16 hot questions took another 1.27 s. One fresh joint request took 5.625 s. [Held-out replays](2026-12-11-l4-trace-replay/report.md) favored registration for two shared handoff states and fresh joint calls for twelve changing verification states within Decider. [Caching action vectors](2026-12-11-l4-candidate-reuse/report.md) raised structured-context throughput from 2.51 to 3.71 correct on-time decisions/s, with the same 24/48 successful offers.
3. **Check who loses access.** [Urgent reserves](2026-12-11-l4-decision-scheduling/report.md) improved correct on-time delivery from 263 to 313 of 384 while reducing accepted cold registrations from 26 to 16 of 28. At width 24 the [shared gateway](2026-12-11-l4-unified-gateway/report.md) delivered 64/96 state decisions correctly on time, including only 20/48 urgent. Matching completed answers alone would have hidden this loss.

## How this relates to re:Invent INV517

The session *Inside the engine that powers Bedrock inference at scale* describes separating prefill and decode when latency goals conflict, placing work where less computation remains, and protecting useful output under overload. The lab measured the interference, the transfer penalty and the benefit of limiting outstanding work. The subsequent two-host tests show when a warm worker is worth waiting for. The physical split used one network and one allocation of workers.

The [four-worker simulation](2026-12-11-simulated-fleet/report.md) predicted 106/108 generations meeting both deadlines with shared priority and 78 with its best fixed split. For repeated decision states, separating encoders and question workers improved delivery from 753 to 790 of 1,152. Unique states reversed the result. These were simulated workloads and differ from the two-host replay. [Measured timing controls](2026-12-11-l4-decision-tail/report.md) found median decision p95 prediction errors of 7.04% at shifted releases and 53.63% at simultaneous releases. Preserve both tests when changing the model.

**Estimate the work remaining, then protect the cache.** In the [two-L4 replay](2026-12-12-l4-routing/report.md), the estimate chose the faster host on all 72 probes. With 2K tokens of work ahead, waiting for a warm 4K prefix saved about 305 ms. For a 1K prefix, going cold saved about 219 ms. On the hotspot trace, remaining work and fixed ownership both delivered 288/288 correct on time versus 274 for fewest outstanding.

**A cache miss can create the next miss.** The [CPU pilot](2026-12-12-routing-pilot/report.md) predicted a cascade. In cyclic traffic, a single misplaced request per repeat dropped remaining-work routing from 768 timely answers to 229 under [FIFO](2026-12-12-l4-routing/report.md) and 584 with [batching](2026-12-14-l4-batching/report.md). A matched delay, deadline guard and space for one more record per worker each delivered 762 under both schedules. Three guard rejections count against the policy. Shuffling removed the sustained effect. Track computed tokens and queue delay separately.

**Standardize the internal generation request.** Keep the public chat API. Pass model-specific prompt IDs, output grammar and sampling controls to adapters, with trusted tier, deadline and owner metadata. In the [live engine comparison](2026-12-12-l4-engine-contract/report.md), chat and constrained tokens each delivered 108/144 correct on time on both vLLM and SGLang. Removing the grammar dropped each engine to 63/144. All 57 invalid answers per engine were parseable JSON with an illegal action value. Validate the actual argument set.

Token identity at input does not guarantee identical decoding. Across engines, 8/12 free streams matched over 24 tokens in the live trial. In the [earlier archived replay](2026-12-12-engine-contract/report.md), only 3/48 pairs agreed on all 256 tokens across different schedules. The contract tests cover one trusted owner and a finite output language. Keep typed state operations and probability-bearing decisions separate.

**Check forecasts against the cost of getting the peak wrong.** In the [Phase 18 CPU simulation](2026-12-12-simulated-planning/report.md), the joint planner gained a median 1.52 points over reactive allocation on recurring demand. It missed the two-point threshold. When the peak arrived six hours early, the forecast lost 9.21 points. The planner gave interactive work a single worker in 65 of 70 peak intervals. The reactive policy assigned at least two in all 70.

**Measure what happens before fallback kicks in.** On 12 new simulated days with an early peak, the [Phase 18B hybrid](2026-12-12-simulated-hybrid/report.md) recovered 9.20 score points over seasonal planning. Waiting for 30 minutes of error observations cost 2.40 points of interactive delivery versus reactive planning across the day. A 15-minute rule cut the loss to 0.87 points but triggered 59 times on recurring demand versus nine. Keep reactive planning as the baseline.

**A hard cap can leave no room to react later.** In [Phase 18C](2026-12-12-simulated-switching/report.md), the original 15-minute rule entered fallback 222 times on 40 recurring days. A two-entry daily cap missed all 40 evening disruptions. Raising the mean forecast error threshold from 0.50 to 0.75 reduced entries to 33 while preserving early-peak delivery. It detected and recovered from 38 of 40 evening shifts.

**Measure sustained misses in each tier.** In [Phase 18D](2026-12-12-simulated-persistent/report.md), one extra interactive level doubled the usual load in that tier but contributed only 0.25 to the four-tier error. The 0.75 trigger left one interactive worker in place for 524 of 640 affected intervals. On-time delivery fell to 37.67% versus 93.92% with reactive planning. All six small changes failed the response criterion. Keep reactive planning as the baseline.

**Count the deadlines lost while confirming a change.** In [Phase 18E](2026-12-14-simulated-tier-errors/report.md), two consecutive forecast misses in one tier caught all six simulated changes often enough to pass the response tests. Only two met the service requirements. For interactive +1, 5,960 of the 6,850 fewer on-time responses than reactive planning occurred in the second 15-minute interval. The rule also exceeded both recurring-day switching limits.

[Known limitations](../knowledge/known-limitations.json) · [Experiment procedures](../docs/) · [Reproduction guide](../docs/replay.md)
