# Phase 17B · Prefix replication and physical routing · P0

**When does a second copy beat waiting for the current owner?** [Phase 15](../results/2026-12-12-l4-routing/report.md) tied fixed ownership on hotspot traffic with one request in flight per worker. Test two complete replicas on separate L4 hosts with continuous batching. Reserve four replicas for a later scaling test.

## Compare placement on identical arrivals

Use the [Phase 5 ramp](../experiments/overload.json) with shared and unique prefixes, a moving hotspot and caches below, at and above capacity. Add the [public replay](phase17a-prefix-residency.md#public-trace-choice) as a separate workload. Freeze [Phase 12 simulator](../results/2026-12-11-simulated-fleet/report.md) predictions for these exact arrivals, worker counts and policies before live scoring. Report per-policy prediction errors.

Compare round robin, fewest outstanding, least estimated work, fixed owner, cache first, predicted completion and predicted completion with deliberate replication. Charge the extra prefill or measured transfer and track displaced blocks. Keep the router's cache estimate separate from observed engine hits.

Replay the cyclic intervention with and without the deadline guard. Retain matched delay, spare capacity and shifted-order controls. Track follow-on misses, computed tokens, queue recovery, per-replica hits, load imbalance and class fairness alongside [shared metrics](../docs/live.md).

## Interpretation

Identify the load and cache pressure where copying improves timely delivery over both fixed ownership and predicted placement without copying. Show where it hurts other classes or simply ties. Treat routing and KV transfer as distinct mechanisms.

## Frozen trial

Registered December 13, 2026 before implementation. Hypothesis: a deliberate second prefill can reduce waiting at the moving hotspot when both caches have space. Under pressure the extra work and eviction may cancel that benefit. All services remain private to the temporary pair. No production routing, persistence, cross-tenant sharing or network KV transfer is added.

### Live comparisons

- Two same-zone Oregon g6.2xlarge hosts each serve an independent BF16 Qwen3-4B replica from the Phase 15 image and model revision. Use vLLM 0.35.0, eager mode, 64-token blocks, eight active sequences and a 2,048-token scheduling budget. The client issues asynchronous streaming requests from one monotonic clock. No response-dependent pacing, retries or admission limits on the main comparison. Reset both caches at each policy boundary. Count all offers including errors once. Keep internal copies out of the offered denominator and include their time through final drain.
- Match seeds 1701–1703 and rotate policy order by repeat. Take the Phase 5 four-stage ramp, class rotation, 4/8/16/8 offers and both deadlines per class. Scale the 21/8/2/21 s spacings by 0.08 to fit the full matrix and stress the pair. Use 10/96/128/192 generated tokens for routing/interactive/background/offline. Score the first access letter on the Phase 2B labeled prompt, plus a complete stream. Each four-offer group has a unique 8K record, a rotating 4K record and two references to a hot 4K record. Move the hotspot to the other host halfway through peak load. Each owner has four 4K keys including its hot key. Keep the same arrivals and prompts for nominal shared working sets below, at and above capacity (six, four and three 4K records per host plus a null and a tail block). Cache starts empty. One-off and in-flight KV compete with shared records.
- Replay the identical [Phase 17A private window](phase17a-prefix-residency.md#frozen-trial) separately with its three seeds, original offsets, length caps, structural score and hot/other objectives. Use the Phase 17A capacity on each host. Only full leading groups of 512-token blocks count toward the router estimate. Do not publish the original trace or derived per-offer public inputs.
- Compare round robin, fewest outstanding, least remaining work, fixed owner, cache first, predicted completion and that same predictor with proactive replication. Estimate service from Phase 12 calibration, subtract elapsed time from outstanding work and maintain independent whole-key LRU estimates per worker updated on completion. Never use future answers or actual hit counts in placement. Cold requests can leave incidental copies in any arm. On the second observation of a shared key, admit at most one internal prefill of that prefix plus a fresh suffix on the other host if that host has no known or pending copy. Charge the actual prompt, generated token, service and displaced blocks. Verify subsequent observed hits separately from predictions. Count real hashed removals via an observation-only block pool hook on the batched runs.
- For the causal control retain the original Phase 15 serial FIFO, priming, calibration, 150 ms objective, 16 and 17 record capacities, cyclic and deterministic shuffled orders, owner/fewest/remaining/guard policies and clean/cold/matched-delay triggers. Use the original release schedule and feedback criterion. This compares one forced copy with a queue-only stall without mixing in continuous batching. Keep these results separate.

### Predictions and acceptance

Freeze the Phase 12 generation simulation for every batched policy, arrival, seed, capacity and two-worker configuration before scoring. Use measured single-GPU curves with interpolation for unseen sizes, assume valid answers, model copies as extra generation and disable host spill. Model a single reusable prefix per offer. Save paired input digests and per-run predictions. Freeze the separate Phase 15 intervention pilot with its own earlier timings. Report delivery and throughput errors by policy, preserving the original simulator validation.

For each pressure level and the public workload require more timely correct or valid answers and a higher useful rate than **both** fixed ownership and predicted placement within the same repeat in at least two of three repeats. Report pressure, stage, class regressions and ties even on failure. Include warm versus observed hits, replica load, queue recovery, token gaps and first-token p50/p95 per repeat and pooled. A reduction in simulated cost alone cannot establish a physical win. Verify independent counters, served usage, dropped work, scheduler totals and matching offered inputs. Reject duplicate runs, unmatched delays and incomplete evidence. Keep failure archives, then retry only unscored cells on the same pair within budget.

### Boundaries and cleanup

Use the dedicated lab network, one GPU lock per host, pair-specific ready/done signals and the existing failure signal. Source snapshots include the prediction freeze. Allow only the planned two hosts, up to four hours from first provisioning (about $8.06 with disks and addresses plus archive charges). Require approval of the pair plan before provisioning. Stop work by 207 minutes, preserve the 225-minute local shutdown and both 239-minute termination schedules. Verify both private archives and release the pair promptly. Confirm both terminations, both disk removals and removal of the temporary security group, policies and timers. Local checks use fixtures and archived single-host calibration only.
