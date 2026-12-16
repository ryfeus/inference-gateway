# Phase 14 · Physical prefill and decode separation

## Hypothesis and budget

A dedicated decode GPU should shorten the long pauses during a burst of prefills. Moving KV and concentrating all decode on one GPU may erase this gain. Test both effects on the same two L4s. The December 12 approval is for two Oregon g6.2xlarge hosts for up to four hours, including setup and retries. At the earlier $0.9776 per instance-hour, the compute ceiling at that rate is $7.82, plus storage, network and addresses. Use the same zone and the same pair throughout. Stop early on completion or an unusable transport. No automatic replacement or extra capacity.

## Boundary and handoff

Only the opt-in lab runner changes. Terraform adds a second worker and private TCP between members of a temporary pair group for HTTP, handshake and dynamic UCX ports. No public ingress. Each worker retains its local shutdown and independently named scheduler cutoff. Keep the same private storage, SSM, host lock, account verification and source pin. The trusted client on the first host uses the pinned Qwen3-4B revision. Each split offer gets a fresh request ID. The producer returns one token and a lease on KV blocks. Append that token to the original input for the decoder, request exactly the remaining tokens, and require a successful load. Measure from release through both calls. No duplicate first token, transparent retry or fallback to local full prefill. No change to the public gateway or engine ownership model.

## Paired trials

Use vLLM eager BF16 with eight slots per engine, 2,048 tokens per scheduling iteration and identical context limits. Run three paired repetitions with rotating arm order. Compare round-robin complete replicas, tuned complete replicas (shorter prefill chunks, load-aware placement and priority), one producer plus one decoder, and the same split with FP8 KV if supported. Hold model weights, ordered token inputs, requested output lengths, greedy decoding and clocks fixed. Keep both conventional controls. Flag FP8 backend differences. For each arm and repeat:

1. Verify versions, effective settings, stream counts and transfer counters. Exercise a labeled retrieval set with a balanced four-letter key and separate continuation tokens. Pair full token sequences as a numerical diagnostic. The quality gate concerns the retrieved label only.
2. Repeat the [Phase 3 barrier](../experiments/prefill-contention.json) with quiet, burst-only and combined controls. Four 112-token prompts stream 256 tokens. Once all four have delivered at least 24, release four matched 8,208-token prompts for 32 outputs. Start with reset caches. Separately seed the common 8K prefix on each prefill-capable host with a distinct suffix and repeat the burst. Record actual hits. No priming in the primary cold test.
3. Run isolated probes and a mixed open-loop ramp with 512/256, 4,096/512, 16,384/128 and 1,024/2,048 input/output sizes. Preserve scheduling delays, recovery and final drain. Score the first two as interactive, the third as background and the fourth as offline under [Phase 5 deadlines](../experiments/overload.json). Include all offers in the denominator. Measure separate cold-start and primed-cache behavior. Record per-GPU samples, both queues, preemptions, KV bytes, transfer durations and failures, output token IDs and client timestamps.

## Acceptance and failures

Choose the complete replica control with the most mixed-ramp wins across repeats, breaking ties by higher useful token rate then shorter incumbent p95. For each split, require all of the following against that fixed control:

- At least 50% lower cold combined incumbent p95 gap, at most 20% higher arrival p95 first-token time. Use medians of the three repeat p95s, with the Phase 3 interference window. Report coverage, worst stall, p99, token one to two and completion latency. Also show pooled tails separately.
- At least 90% of the control's median mixed useful output tokens/s through drain. Report both deadlines, attainment by class and estimated compute cost per success.
- At most one percentage point lower pooled labeled accuracy and zero unexplained handoff failures. Report any token drift separately. A transfer can move the pause after token one even when both latency thresholds pass.

Reject duplicate or missing offers, broken streams, impossible clocks, unmatched inputs, silent recomputation, absent transfer evidence and premature barrier release. Test these checks locally. Stop a failing arm, preserve diagnostics, and distinguish a compatibility failure from a performance loss. Record every attempt. Restore and verify both final manifests after processes have drained. Verify both terminations, disk deletion and cutoff removal. Three repeats on two hosts do not validate fleet scaling.
