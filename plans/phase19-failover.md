# Phase 19 · Warm and cold failover · P0

**When does changing hosts cost more than waiting?** Start with two self-hosted L4s. Keep the model loaded on both. “Cold” means the fallback lacks the reusable prefix.

## Compare recovery strategies

Replay the same arrivals with deterministic saturation, 429 and 503 refusals, slow responses and replica termination. Include a healthy control. Sweep prefix length, primary queue depth and spare fallback capacity. Compare immediate rejection, bounded waiting with jittered backoff and one safe retry, warm fallback and cold fallback under one original deadline. Include unrelated traffic on the fallback to measure collateral eviction and delay.

Keep the [gateway contract](gateway-contract.md) intact. Use an isolated experiment driver for explicitly replay-safe synthetic generations only. Require proof that the first attempt did no work and no response was committed to the caller. An ambiguous timeout or lost connection is insufficient. Stop on disconnect, propagate cancellation upstream and never retry after the first response byte. Never replay a partial stream or state mutation. Preserve 429 retry guidance, upstream 503, connection failure 502, pre-header timeout 504 and disconnect propagation.

## Decision rule

Test each failure boundary deterministically on CPU before live testing. Reconcile attempts to one logical offer. Measure failover time, added latency, fallback hits, duplicate or abandoned computation and recovery of both queues. Compare [per-class goodput](../docs/live.md) for redirected and existing traffic. Report where waiting or rejection protects more useful work. Qualify any availability claim by target warmth and remaining deadline.

## Frozen trial

Registered December 13, 2026 before implementation. Hypothesis: a warm spare can beat waiting behind a deep primary queue. A cold spare with other work can cost more timely answers than it restores. Keep the live gateway, authorization scopes, persistence, native decisions and state APIs unchanged.

### Workload and cost

Use two independent same-zone Oregon g6.2xlarge L4s with Phase 17B's pinned vLLM and Qwen3-4B, BF16, eager execution, 64-token blocks, a 2,048-token scheduling budget and 16K plus two blocks per worker. One client FIFO per worker isolates dispatch and eviction effects. Each repeat uses seed 1901, 1902 or 1903. Rotate policy and fault order. Compare all four policies on exactly matched offered prompts and arrival offsets with fresh caches. No public data.

- Factorial sweep of 1K or 8K target prefixes, one or five simultaneous primary blockers and zero or four fallback blockers. Run healthy, full primary admission queue, pre-dispatch 429, pre-dispatch 503 and slow response with each combination. Blockers produce 30 tokens. Submit one 10-token target at 50 ms. Release two unrelated sweeps of eight 1K fallback records beginning at 200 ms, every 120 ms then every 350 ms starting at 1,600 ms. Two primary probes at 2,000 and 3,500 ms measure recovery. Probes and sweeps produce four tokens. Count blockers as background and all other offers as routing under the [original class limits](../experiments/overload.json), including 5 s to first token and 10 s to finish routing. A correct answer requires the Phase 2B access letter and a complete stream. Count errors and rejections once against the original clock.
- Prime both hosts before each group. Keep the primary target warm, with a distinct blocker key. On the fallback first prime eight unrelated 1K prefixes, then enough ballast to fill 16K including the target or a same-size unrelated stand-in. Only the warm policy primes the actual target there. Measure preparation costs separately. Check hit tokens, nonlinear queue effects, prefill, block loss and drain. Fallback spare capacity here means service headroom at fixed KV capacity.
- After every 8K cell stop the primary serving container, verify termination and repeat the four policies from an independent client with a failed health check before any POST. Use 8K, idle fallback and the same two fallback sweeps. Omit primary blockers and probes while the replica is absent. Restart both engines for the next cell. This tests loss of an actual serving process before admission. Ambiguous in-flight loss is a separate CPU safety test.

### Failure boundaries

Use a private driver, never a generic POST retry facility. Policies are immediate refusal, one bounded primary retry after the indicated delay plus deterministic jitter, immediate redirection to the warm replica and immediate redirection to the cold replica. All accept normally when healthy. Inject saturation at the measured full FIFO, and explicit 429 and 503 at a controlled admission boundary before any model call. Return one second of retry guidance. A primary retry reserves one waiting slot. Guidance for that origin applies to its retry. Slow response holds the completed primary stream behind the synthetic header boundary until the original deadline. Charge all abandoned computation. The process-loss test returns a pre-dispatch 502 on the failed health probe. A second primary probe may still fail.

Only the isolated, explicitly safe target can take a second attempt. Require a trusted local no-submission record, zero caller bytes committed, no disconnect and time remaining. Never convert a remote HTTP error alone into proof. Do not retry submitted requests on timeout, connection loss or stream failure. Propagate cancellation and close the response. Before headers preserve 429 guidance, 503, 502 and 504. After commitment close the stream without fabricating completion. Test every boundary and duplicate attempt protection on CPU before provisioning.

### Analysis and acceptance

For each paired combination require more timely targets and a higher combined useful rate than both rejection and waiting, with no decline in existing fallback timely count, in the same repeat in at least two of three repeats for a fallback win. Report ties, regressions, isolated fault effects and remaining time at dispatch. Compare policies per class, with correct on-time count per offer and per second from time zero through final drain. Separate pooled TTFT and token gap distributions from repeat tails. Reconcile each logical offer, attempt, stream, rejected or abandoned work, worker counters and iteration totals. Any duplicate model submission or unproven retry invalidates the run.

### Budget and cleanup

Use the existing private pair and lab timers for the new trial only after phase-specific approval. Four hours for two workers with disks and addresses is approximately $8.06 plus private archive charges. The workload deadline is 207 minutes from provisioning, with host shutdown at 225 minutes and scheduled termination at 239 minutes. Use the GPU locks, retain failure records and resume only missing work on the same pair. Restore both archives, verify checksums and remove the workers, disks, timers, temporary policies and temporary security group promptly. No other workers are planned.
