# Phase 18 · Can demand forecasts pay for model switches?

The INV517 session describes a one-hour forecast and a roughly 30-minute switch. Treat both as illustrative. Run this extension before Phase 17. It makes no changes to production serving, infrastructure, routing or stored customer data.

## Hypothesis, budget and decision rule

Planning jointly across models, roles and service tiers will beat both a trained fixed assignment and a reactive joint planner on recurring demand. Check separately whether switching models adds value over adapting just the tiers and roles. Test the counterexample of a shifted daily pattern. Budget up to two local CPU hours including verification, less than 2 GiB of private outcomes and no cloud spend.

Freeze the [fixture](../experiments/fleet-planning.json) and these rules before running. Score each 15-minute interval by the weighted mean of four within-pool on-time percentages. Give interactive generation and urgent decisions weight two each, batch generation and regular decisions one each. Average equally across the 96 intervals. This keeps decision volume from setting the entire objective. A generation must meet both original Phase 5 deadlines. A decision must finish correctly on time under the Phase 9C reference label. Include all scored offers, including withdrawals, rejections and timeouts. Report registration work separately. Preserve each pool's count, useful completions/s and generation's useful tokens/s over the full day.

- Require at least **2 percentage points** over both fixed and reactive on the same repeat in at least two of three recurring test days. Also require pooled on-time attainment for each protected tier to be within 2 points of or above each control. Report a miss without retuning.
- Attribute a material benefit to model movement only if the joint forecast gains at least 2 points over the forecast with model counts frozen on two of three recurring days. Report switches and unavailable worker-hours. Keep stress results separate. Do not claim robustness if the planner loses to either primary control in a stress scenario on median paired score.
- Check forecast error by pool and lead against persistence. Compare scored service with the training estimates. Repeat the original Phase 12 validation and preserve the failed decision p95 check. No production sizing or tail-latency claim.

## Experiment

Use eight simulated L4s and two models, one generative and one typed decision model. Reserve at least one worker for each model/tier pool. A pool may use full replicas or separate prefill/decode or encode/query workers. At each boundary start at most one cross-model move. The donor goes offline immediately and remains unavailable for the full switch duration. Never count it twice. Tier and role changes within a loaded model are free at drained boundaries. No worker purchases. Charge every worker for the full day, including switching and idle time.

Use the unchanged [Phase 12 event simulator](../benchmarks/fleet_sim.py) to replay cold, independent bursts at each demand level, worker count and legal role split. Use identical requests across layouts. Within a burst retain cache, contention, queues, transfers, batching, cold registrations and withdrawals. Confirm that **every** burst drains before its next release, or fail the experiment. Fresh keys between bursts eliminate carryover. Independent pools have independent links. This design tests scheduling around recurring bursts. It cannot estimate steady-state utilization or validate cache retention over a model change.

Use three earlier synthetic daily histories and separate calibration burst orderings. Use three independent test seeds and held-out burst orderings. Plans see completed intervals only. Forecast with the median of the previous three days at the same time of day. Persistence repeats the last observed interval. Both plan four intervals ahead, execute the first action and replan. End the horizon at the test-day boundary. Compare the following on paired demand.

1. Best fixed layout on training history, also the initial model counts of every policy.
2. Reactive joint planning with persistence.
3. Seasonal model planning with approximately equal tier pools and full replicas.
4. Seasonal model and tier planning with full replicas.
5. Seasonal tier and role planning with model counts frozen.
6. Seasonal joint planning with all choices enabled.
7. An offline upper bound with full knowledge of scored demand and service, subject to the same supply and move rules. Keep this diagnostic separate from deployable policies.

Stress timing shifts, unpredictable demand, tighter supply, switching time, service costs, link speed and admission jitter independently. Record results by seed and policy. Check no future leakage, illegal splits, duplicate offers, over-allocation, missing terminal outcomes or switches past the horizon. Validate the optimizer against exhaustive choices on small cases. Export the assumptions, results, digests and a private replay archive locally. No model weights, credentials or external services are required.
