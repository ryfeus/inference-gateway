# Phase 21 · Gateway policy overhead · P1

**Does the thin proxy’s 1.39 ms median first-token overhead generalize to active scheduling?** The [original measurement](../results/2026-12-09-l4/report.md) used eight warm matched generation pairs. [Phase 11](../results/2026-12-11-l4-unified-gateway/report.md) showed that under load the gateway can change which requests complete.

## Isolate the cost of each policy

Compare direct serving, transparent forwarding, admission control, cache tracking and full routing. Add one feature at a time. Replay fixed backend responses locally first, then use identical live replicas for the end-to-end comparison after approval. Increase concurrency from serial requests to saturation. Include warm and cold prefixes, bursts and disconnects.

For overhead, force the same backend assignment and admission outcome, alternate path order and pair requests by ID. Separately let each policy make real decisions under identical open-loop demand. Report all offers here, including refusals and timeouts, so dropped slow requests cannot masquerade as a faster proxy.

## Interpretation

Measure median, p95 and p99 added latency, gateway CPU, queue time, cancellation cleanup and [per-class throughput](../docs/live.md). Report sample counts and split gateway processing from backend time. State the policy, concurrency range and percentile for which the millisecond claim holds.

## Frozen trial

Registered December 14, 2026 before implementation. Hypothesis — with one warm stream a forwarding path adds a few milliseconds at the median. At high concurrency gateway work and different backend schedules can amplify the tail. A change in which callers get through can also move latency. Score matched overhead and open-loop delivery separately.

### Paths and isolation

Use the same streaming completions protocol for direct, forward, admit, track and route. Direct goes to the assigned replica. Forward uses the gateway's streaming transport without an admission cap. Admit adds the gateway semaphore and waiting limit. Track adds a per-host digest index for successful synthetic prefixes. Route also scores both hosts by outstanding calls plus a two-call penalty for an absent prefix, breaking ties toward the original assignment. Release outstanding load on every exit. In matched trials compute the recommendation but force the original host. In active trials follow it.

Run the gateway in its own loopback process on the client host. Use the existing Forward and Gate classes with an isolated synthetic adapter. Allow only the two configured origins and one disposable synthetic trust scope. No shared-gateway prefix reuse, production configuration, owner mapping or state mutation. No automatic retries. Mark duplicate IDs before entering admission. Keep a slot through close, preserve backend status and streaming bytes, stop on disconnect and charge any abandoned computation. Enforce a total timeout and finite queue wait. On the client, score only complete streams with exact prompt and generated counts. Keep rejected, timed out and disconnected offers in active denominators.

### Matched paths

First run the full protocol over real local TCP against two fixed SSE responders, then run the pinned BF16 Qwen3-4B on two identical Oregon L4s. Compare the environments separately. Use seeds 2101, 2102 and 2103. For each repeat replay 48 IDs per prefix condition and width, with distinct 512-token heads and 16-token suffixes and eight greedy output tokens. Use synchronized waves of 1, 4 and 24, draining between waves. Rotate the four service classes and alternate host assignment. Reset both caches between paths. For warm groups prime each head on its assigned host with a distinct suffix, for cold groups use fresh heads. Set the matched admission cap to 24, enough for all offers. Alternate forward and reversed path order across matched blocks and repeats. Compare each ID with its direct observation and the previous path. Require identical IDs, payloads, planned and actual hosts, cache exposure and successful admission. Report output agreement separately because concurrent schedules can change greedy continuations.

### Active decisions and cancellation

For each path and repeat use the same two open-loop bursts of 24 requests at zero and one second. Use 1,024-token heads, 16-token suffixes and 32 output tokens. Half the heads are warm on one known host, alternating between aligned and displaced placement, half are cold. Set eight active slots and eight waiting slots with a 150 ms queue limit for admit, track and route. The fixed responders delay the first token and pace output to exercise contention. Direct and forward keep their uncapped behavior. Compare all offered, valid timely per offer and per second through drain, per-class counts, TTFT and gaps, cache use, queue time, prompt work and generated tokens. Use the [original class deadlines](../experiments/overload.json) from scheduled arrival. Keep prefill preparation outside the timed interval and record it separately.

Run four separate disconnect probes per path per repeat. Close after token one on a 128-token generation and verify client closure, gateway release and backend drain. Report cleanup separately from overhead. Record backend counters even for abandoned streams. A GPU may compute past disconnect. Keep these probes out of the successful matched pairs.

### Decision and audit

Report median, p95 and p99 of signed paired differences in first-token and completion latency in ms. Preserve negative values, sample counts, pooled distributions and individual repeats. Treat the historical 1.39 ms as a reference. For each matched path, width, prefix state and percentile call overhead low single-digit only if the pooled added first-token statistic is within ±5 ms and at least two of three repeats meet that same bound. No substitution of forced results for live admission. Time the backend leg from gateway dispatch to first stream data separately from queue wait and gateway handling. Measure process CPU for each path and report per offer. Check observed gateway and backend cleanup, counters, terminal probes and both archives. Distinguish stream validity from semantic accuracy.

### Resource budget

Use two same-zone Oregon `g6.2xlarge` workers, each with one L4, for at most four hours after phase-specific approval. Estimated $8.06 with disks and IPv4 plus private archive charges. Use the paired lab locks and fixed limits of 207 minutes for work, 225 minutes for shutdown and 239 minutes for scheduled termination. Retain failed archives and resume only missing work within the original time limit. Restore and verify both worker manifests and the source digest, then remove the pair, disks, schedules, timer policies and temporary security group. Keep private records under `.lab/`.
