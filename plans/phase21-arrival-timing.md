# Phase 21 · Arrival timing on local CPU

Frozen December 14, 2026 before capture. The [first trial](../results/2026-12-14-l4-gateway-overhead/report.md) had just six waves of 24 requests per condition. Even paced local replies showed a substantial tail. Does a wider spread in arrival times reduce the signed first-token delay of forwarding? This extension tests the client, HTTP relay and fixed responders. It cannot identify GPU scheduling effects.

## Paired design

Use the original direct and uncapped forward paths, client, gateway transport, four service classes, [deadlines](../experiments/overload.json) and two paced streaming responders on loopback. Keep each server and the client in separate processes. Time each responder from ASGI ingress to its first outgoing body on the common monotonic clock. Require one submission per ID to the assigned responder with the original serialized payload, eight fixed tokens, complete framing, correct usage and clean drain. A mismatch invalidates the run. Leave the original admission, routing, cache, failure and disconnect results intact.

Use three repeats with seeds 2111, 2112 and 2113. After an unscored full wave through each path, run 48 blocks per repeat. Each block supplies a new set of 24 synthetic 528-token prompts, half to each host and six per class. Use the original warm template with distinct suffixes. The fixed responders have no model cache. Match the same 24 requests across both paths and three spans. For each block draw 24 independent uniform values, rescale the minimum and maximum to 0 and 1, then multiply by 0, 25 or 100 ms. Release each wave on one clock regardless of preceding request progress. Drain between waves. Cycle over all six span orders and balance which path goes first within each span. Exclude warm-up, setup, trace reads and inter-wave idle time from service rates.

## Decision

Subtract direct from forwarded latency for each matched ID, from scheduled release. Preserve signed values. The primary hypothesis is that the 100 ms span lowers pooled p95 added first-token time by at least half versus simultaneous release, with the same reduction in at least two repeats. Require a positive simultaneous p95 and all requests valid and timely in both arms. Treat 25 ms as a diagnostic. Separately retain the [Phase 21](phase21-gateway-overhead.md#frozen-trial) ±5 ms criterion for each percentile, pooled and in at least two repeats. Report median, p95 and p99, completion, observed concurrency, send lag, responder service, gateway CPU, per-class delivery and token gaps. Count 144 paired blocks and 3,456 pairs per span. Requests within a wave share timing, so report results by repeat and wave as well.

Use at most 30 minutes of local capture time and 500 MiB of private data. Shut down all child processes on exit. Keep raw timings in an ignored directory. Rebuild the tables and figure twice from that capture. Do not provision cloud resources.
