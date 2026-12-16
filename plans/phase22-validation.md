# Phase 22 · Which simulated effects survive live scheduling?

Frozen December 14, 2026 before implementation. Preserve the original [decision](phase13-decision-tail.md), [arrival](phase21-arrival-timing.md) and [planning](phase18-fleet-planning.md) results. Reuse synthetic contents on new hardware. These are schedule and host replications, with no new semantic labels or production traffic.

## Independent Decider trials

On each of three isolated workers replay both Phase 13 workloads, three repeats, original tie and omitted controls, plus paired early and late 4K registrations. Use offsets ±5, ±15 and ±30 ms respectively, fixed by host index. Offset and host are confounded, so compare within each host. Preserve Phase 13 order, full-pass checks, all 96 decision offers, withdrawals, queue capacity, deadlines, charged cold work and drains. Freeze Phase 12 and calibrated scheduled predictions, using only isolated probes for local calibration. Observed order is diagnostic. Hypothesis — shifted predictions transfer but simultaneous releases remain unreliable. Require median absolute p95 and goodput errors ≤20% and mean absolute attainment error ≤10 points separately for shifted and tied schedules. Report per-host and pooled comparisons, sample counts and misses.

## Arrival spacing on two generation replicas

Use Phase 21 Qwen settings, the first 12 complete blocks per seed (2111–2113), both orders and all six span permutations twice per repeat. Each block sends the same 24 warm requests directly and through forwarding with 0, 25 and 100 ms spans. Reset and prime before each path. Require matching prompt digests, destinations, 512 cached tokens, eight output tokens, successful drain and consistent counters. Keep signed differences per ID from scheduled release, individual waves, overlap, class deadlines and token agreement. Primary test — 100 ms lowers pooled p95 added first-token latency by at least 25% versus zero with a positive baseline and the same direction in at least two repeats. Treat 25 ms as a control. Do not infer the benefit of delaying ready work. Keep CPU results separate.

## Switching, reuse and service capacity

On the three Decider workers stage both pinned models locally. After the FIFO trial, time a healthy idle Decider shutdown to Qwen readiness, then Qwen shutdown to Decider readiness. Record first-use setup separately. Use health probes, excluding download time and model registration. Test the assumed 30-minute move. Bound availability conservatively with the slowest observed transition rounded up to a 15-minute interval.

Replay the Phase 18 recurring held-out interactive inputs, one repeat per host (1801–1803), one Qwen replica, levels one and two. Send four or eight pairs one second apart, reversing level order on the middle host. Replay each burst after cache reset and immediately again without reset. Keep Phase 5 routing and interactive deadlines, token counts, usage, rejection and drain. Hypothesis — original one-worker attainment is within ten points of cold service at both levels and retained cache improves delivery. Require a positive pooled improvement and same direction on at least two hosts for a cache benefit. No claims for split stages or unsampled tiers.

Replay all seven original Phase 18 policies on recurring and six-hour early demand. Compare original, measured move delay only, then measured delay plus cold or retained service at the two tested cells. Keep training fixed and compare median weighted scores, policy ranks and paired forecast minus reactive differences with the original two-point threshold and protected-tier limits. These are sensitivity tests on simulated fleets.

## Budget and evidence

Five Oregon g6.2xlarge workers for at most four hours under one approval. Estimate $20.15 including five encrypted 220 GiB roots and IPv4, plus private archive charges. Require explicit cost and teardown approval before apply. Two hosts share the temporary pair group. The three independent hosts need no inbound rules. Use Terraform, SSM, GPU locks, 207-minute work limit, 225-minute shutdown and 239-minute independent cutoffs. Reject duplicate targets, archive failures, resume collection separately and retry only incomplete work within the original limit. Verify source and all inventories then remove instances, volumes, schedules, timer policies and pair networking. Retain private archives. No shared serving changes. Test invalid schedules, duplicates, incomplete evidence and replay offline. Publish scoped results, repeat tables, figure, provenance and reproduction steps.
