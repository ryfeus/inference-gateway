# Phase 21 · Arrival timing changes the cost of forwarding

**Spreading 24 arrivals over 100 ms cut p95 added first-token latency from 102.65 to 15.74 ms (85%) on local CPU.** A 25 ms spread left the median peak at 24 simultaneous requests and the paired p95 rose to 107.35 ms. With the wider spread the median peak was ten through the relay. This changes the amount of overlapping work. The experiment varied when requests arrived. It did not test holding back requests that were already waiting.

[Design and thresholds](../../plans/phase21-arrival-timing.md) · [CPU replay](../../docs/phase21-arrival-timing.md) · [Original two-L4 results](../2026-12-14-l4-gateway-overhead/report.md) · [Provenance](provenance.json)

## Same callers, different arrival times

The client sent each set of 24 synthetic requests directly and through the uncapped relay to the same two paced HTTP responders. The paths took turns going first. For each request, subtract the direct latency from the forwarded latency, measuring both from that request's scheduled release. The following numbers are percentiles of those differences. All 20,736 measured requests finished on time.

| Arrival span | Added first token p50 / p95 / p99 (ms) | Added completion p50 / p95 / p99 (ms) | Median peak in flight, direct / relay |
|---|---:|---:|---:|
| Simultaneous | 26.18 / 102.65 / 126.44 | 26.11 / 97.90 / 122.88 | 24 / 24 |
| 25 ms | 33.02 / 107.35 / 130.47 | 35.09 / 103.50 / 129.09 | 24 / 24 |
| 100 ms | 2.22 / 15.74 / 63.69 | 2.78 / 16.56 / 68.53 | 9 / 10 |

![Pooled and individual repeat percentiles for the three arrival spans](arrival-timing.png)

The registered test required the 100 ms span to at least halve p95 added first-token time when pooled and in at least two repeats. All three passed. The paired p95 fell from 101.58 to 14.82 ms, 103.30 to 26.22 ms and 103.19 to 11.43 ms. Only the 100 ms median passed the original ±5 ms rule. No p95 or p99 did. [Repeat and pooled results](added.csv)

**One wave matters at p99.** In the 100 ms condition, 17 of the 18 requests delayed by over 100 ms shared one block in the second repeat. Its repeat-wide p99 was 213.83 ms versus 43.00 and 30.23 ms in the other repeats. All requests remain in the estimates. The 3,456 pairs per span share 144 matched waves. Treating thousands of individual requests as independent would overstate the evidence.

## Where the delay appeared

The client and responders used one monotonic clock. For simultaneous arrivals, the p95 added time from client launch to responder ingress was 108.07 ms. At a 100 ms spread it fell to 11.37 ms. This interval includes HTTP, event-loop scheduling and the extra relay hop. The p95 difference in the time from responder ingress to first outgoing body was under 1 ms in all three conditions.

A post-run check isolates the 173 largest simultaneous first-token delays. Those requests waited an average of 119.77 ms longer through the relay. Their mean differences were +10.10 ms waiting for client launch, +119.59 ms reaching the responder, −2.48 ms inside it and −7.44 ms on the return path. These means use the same requests and add up. Component percentiles need not add up. [Individual paired timings](pairs.csv)

| Span | Direct on time/s | Relay on time/s | Relay CPU ms/offer | Relay p95 token gap (ms) | Median relay wave through drain (ms) |
|---|---:|---:|---:|---:|---:|
| Simultaneous | 163.82 | 126.59 | 2.45 | 6.78 | 186.84 |
| 25 ms | 201.35 | 136.14 | 2.49 | 7.16 | 174.40 |
| 100 ms | 188.10 | 179.08 | 2.31 | 2.83 | 129.49 |

Every class delivered 864/864 per path and span. Each contributed one quarter of the aggregate rate. Rates include the spread from the first scheduled release through the last close. At 25 ms the relay's own p95 first-token latency improved from 180.13 to 160.44 ms, while direct improved from 136.09 to 103.86 ms. The paired changes still grew at p95. Report direct timing alongside the added delay. [Class results and latency](delivery.csv) · [Individual waves](waves.csv)

## Scope and audit

Each of the three repeats used 48 fresh blocks. Each block used all six path and span combinations. The client matched 528-token request bodies, deadlines, scheduled offsets within a span and destinations. Each responder independently recorded request IDs and body digests. All 864 measured waves drained. The relay released every slot and outstanding request. The fixed responders emitted eight identical tokens per request. They have no GPU, batching engine or model cache.

The [original comparison](../2026-12-14-l4-gateway-overhead/report.md) also measured real admission and routing, warm and cold cache exposure and cancellation. Its seven tables and two charts reproduced byte for byte from the retained captures. The new trial adds a longer fixed-response comparison with instrumented responders. It cannot attribute the original 338 ms live p95 to a GPU scheduling decision or predict how much a live deployment would gain. No cloud resources were used. Rebuilding twice from the new capture produced identical tables, chart and provenance.
