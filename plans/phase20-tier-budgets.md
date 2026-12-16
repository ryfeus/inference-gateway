# Phase 20 · Different prefill budgets by service tier · P1

**Can separate budgets protect interactive streams while batch work still finishes on time?** [Phase 3](../results/2026-12-09-l4-prefill/report.md) tested one budget at a time. [Phase 4](../results/2026-12-09-l4-scheduling/report.md) showed how priority can shift waiting to offline requests.

## Separate scheduling from capacity

Hold total capacity at two L4 replicas, with identical model, KV budget and sequence limits across arms. Mix routing and interactive traffic with background and offline jobs. Vary the mix, including a batch burst during active decode and a reversal of the busy tier.

Compare shared first-come scheduling, shared priority, dedicated tier pools and adaptive routing with spare-capacity borrowing. First use identical prefill budgets across pools. Then compare smaller interactive and larger batch budgets with the same pool sizes and placement policy. Anchor the sweep to the 512, 2,048 and 4,096 token settings from Phase 3.

## Interpretation

Measure ongoing stream gaps, new arrivals’ first and second tokens, batch completion tails, starvation and [per-class useful throughput](../docs/live.md). Include idle capacity and any reconfiguration time. Claim a joint improvement only where interactive stalls fall and batch delivery improves against the matched equal-budget control. Otherwise show the tradeoff.

## Frozen trial

Registered December 13, 2026 before implementation. Hypothesis — reducing the interactive budget limits decode stalls during a burst, while a higher batch budget delivers more jobs on time when the batch queue is long. Borrowing may recover idle capacity at the cost of exposing interactive streams to long prefills.

### Capacity and placement

Use two same-zone Oregon L4s, the Phase 19 pinned BF16 Qwen3-4B and vLLM 0.35.0 in eager mode, chunked prefill, 8 sequences per replica, 8,448-token context, 16-token blocks and 67,584 plus 32 tokens of KV storage per host. Use distinct synthetic prompts, reset both caches between groups and verify zero reuse. No KV transfer or live model changes. The only client runs on the first host, using a single monotonic clock. Assign each offer once, preserve per-stream order, propagate cancellation and fail the group on transport errors, duplicates, missing usage or broken streams. Keep gateway behavior, persistence and authorization unchanged.

Use equal budgets of 2,048 tokens per iteration and asymmetric budgets of 512 on the first host and 4,096 on the second. Recreate engines only between configurations and repeats, recording startup and transitions separately. Rotate configuration and workload order over three repeats with seeds 2001–2003. Replay the same scheduled arrivals and prompt IDs across all eight combinations.

- Shared FCFS and shared native priority both alternate hosts by offer index. Priority uses the [Phase 4 ranks](../experiments/scheduling.json). The asymmetric shared arms test hardware placement without tier affinity.
- Dedicated FCFS sends routing and interactive to host zero, background and offline to host one.
- Adaptive FCFS starts with dedicated placement. At dispatch borrow if the home host has at least four outstanding requests and the other host has at least three fewer and fewer than six. Count dispatched requests through stream closure. Replay placements from recorded events. Report any changes in actual placement between budgets.

### Workloads

Use the Phase 4 deterministic token generator and greedy fixed-length streams. Four ongoing interactive requests start at zero with 512 input and 384 output tokens. Beginning at 1.5 seconds, alternate background and offline at 25 ms intervals with 8,192 input and 96 or 192 output tokens respectively. Starting at 2.25 seconds alternate routing and interactive at 100 ms intervals with 4,096 input and 10 or 192 output tokens. Use these mixes per policy and repeat.

| Mix | Batch burst | First routing and interactive wave | Second wave |
|---|---:|---:|---|
| Balanced | 6 | 6 | None |
| Batch heavy | 24 | 4 | None |
| Reversal | 8 | 4 | 18 alternating routing and interactive requests starting at 24 seconds, 100 ms apart, with 8,192 input tokens each |

Keep all four [Phase 5 first-token and completion limits](../experiments/overload.json) from scheduled release. Validity requires complete stream framing, usage and exact token counts. This synthetic experiment cannot establish semantic quality. Report per-class valid timely count per offer and per second through final drain, TTFT, time to token two, first gap, inter-token gaps, completion p95, first tokens over 30 seconds, dispatched work, prompt and output tokens. Separate per-repeat tails from percentiles of pooled samples. Count worker idle time by the union of outstanding stream intervals on each host and compare with sampled GPU utilization. Measure the time to replace and start the serving processes outside the scoring interval.

### Decision rule and audit

Compare asymmetric with equal within the same policy, mix and repeat. The primary stall statistic pools adjacent incumbent token intervals crossing or inside the window from 1.5 seconds until all first-wave arrivals have a first token. Check all four incumbents are decoding at release. Report worst stalls separately. Require lower p95 stall, strictly more timely batch completions, higher timely batch rate and no loss of timely routing or interactive counts in the same repeat. Require at least two of three paired wins per policy and mix. Retain ceilings, ties and regressions. Keep adaptive placement changes separate from fixed-placement effects.

Reconcile both engines’ settings, stream usage, computed input, generation, preemption and scheduler iterations, including separate short warm-up and end probes to expose delayed logger writes. Stop on unexplained work. Verify paired manifests and input hashes. Keep private invocation data in the ignored lab directory.

### Budget and cleanup

Two approved Oregon `g6.2xlarge` workers for up to four hours cost an estimated $8.06 including disks and IPv4, plus private archive charges. Use the lab locks and limits of 207 minutes for work, 225 for local shutdown and 239 for scheduled termination from provisioning. Retain failures, resume missing work only within the original budget and verify removal of both workers, disks, timers, temporary policies and networking as soon as collection verifies.
