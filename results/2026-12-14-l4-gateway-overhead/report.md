# Phase 21 · What does the gateway add to first-token latency?

**Warm forwarding added a median 1.31 ms with one stream and 1.39 ms with four. With 24, the median reached 11.70 ms and the p95 of paired differences reached 338 ms.** The [original 1.39 ms](../2026-12-09-l4/report.md) came from eight warm pairs. These results support a low median at light concurrency. They give no general bound on the delay an individual caller will see.

Admission changed the answer more than routing did. In two live bursts, forwarding delivered **144/144** valid streams on time. Each path with eight active slots delivered **24/144**. Routing brought the first token sooner for the admitted callers, but the entire second burst went unserved.

[Registered trial](../../plans/phase21-gateway-overhead.md#frozen-trial) · [Replay](../../docs/phase21-gateway-overhead.md) · [Provenance and teardown](provenance.json)

## Hold the destination and outcome fixed

Each comparison used 48 prompts in each of three repeats. The client alternated between two replicas and released waves of 1, 4 or 24 requests. Every path admitted every matched request on its original host. Every live warm prompt reused 512 of 528 input tokens and every cold prompt reused zero. The driver matched IDs and payloads, reversed path order across blocks and requested eight greedy tokens each time. It subtracted the direct time for each request before taking percentiles.

Forward adds a streaming HTTP relay. Admit adds a semaphore with room for all 24 matched requests. Track adds a per-replica prefix index. Route also computes a placement from cache location and outstanding calls. Only the separate burst test follows that recommendation. The isolated loopback adapter uses the gateway's existing forwarding and admission code. The shared gateway and its trust boundaries are unchanged.

![Added first-token latency by path, concurrency, prefix state and percentile for fixed responses and two L4s](latency.png)

The registered rule requires a signed difference within ±5 ms both pooled and in at least two of three repeats. Each of the 24 live cases compares one path, width and prefix state with direct.

- **Median** passed in 23/24 cases. At widths one and four, every median fell between +1.01 and +2.38 ms. Warm forwarding at width 24 was the exception. Its repeat medians were +39.12, +0.59 and +43.27 ms.
- **P95** passed in 8/24 cases. At width one, all four cold paths passed, as did warm forwarding and tracking. At width four, only warm forwarding and admission passed. Forwarding came close to the limit at +4.97 and +4.98 ms for the two warm widths.
- **P99** passed in 0/24 cases. There are just 144 pairs per case, grouped into six waves at width 24. Treat the extreme percentiles as descriptions of this trial.

### Where the time went

| Live warm path | Width | Added first token, p50 / p95 / p99 (ms) | Added completion, p50 / p95 / p99 (ms) | Gateway CPU (ms/offer) |
|---|---:|---:|---:|---:|
| Forward | 1 | 1.31 / 4.97 / 5.37 | 1.28 / 2.91 / 3.47 | 4.40 |
| Route | 1 | 1.23 / 5.53 / 7.68 | 1.86 / 3.73 / 4.26 | 4.43 |
| Forward | 4 | 1.39 / 4.98 / 7.15 | 1.78 / 4.58 / 6.20 | 3.20 |
| Route | 4 | 2.06 / 5.41 / 7.29 | 2.24 / 4.33 / 4.94 | 3.42 |
| Forward | 24 | 11.70 / 338.01 / 355.66 | 13.12 / 324.85 / 343.52 | 3.27 |
| Route | 24 | 3.34 / 338.56 / 346.58 | 4.24 / 324.87 / 334.24 | 3.23 |

For one warm stream, the median paired change from each preceding path was +1.31 ms for forwarding, +0.10 for admission, +0.23 for tracking and +0.12 for routing. Each median comes from its own distribution. The routed request spent a median 0.25 ms in gateway preparation, 0.019 ms acquiring a slot and 51.09 ms from dispatch to first response data. That last interval includes transport. Process CPU covers the full stream, including work after token one. [Gateway timings](gateway.csv) · [All repeat and pooled differences](added.csv)

With 24 warm streams, forwarding's p95 preparation was 1.96 ms and its p95 dispatch-to-first-data interval was 400 ms. The p95 time to first token was 440 ms direct and 477 ms forwarded. **The p95 of individual changes was much larger.** Each replica served 12 callers with eight sequence slots. In a post-run check, 97/144 callers changed first-token rank within their replica and wave. Of 16 delayed by over 100 ms, 15 moved from the first eight responses to the last four. Another 15 received a token over 100 ms earlier. These ranks measure client receipt order. They cannot identify the internal scheduling decision for an individual request.

Cold forwarding at width 24 illustrates the same risk. A median of −3.13 ms coexisted with a p95 of +783 ms and p99 of +865 ms. Across the four gateway paths, 3,432/3,456 live pairs had identical output token IDs. Of 24 differences, 23 occurred at width 24. All fixed replies matched. [Paired differences, ranks and output agreement](pairs.csv)

### Fixed responses

The local control used two paced streaming responders over TCP, with no model or GPU cache. Warm and cold labels vary the input and index setup. At widths one and four, all 16 medians and p95s passed, as did 14 p99s. At width 24 none passed. Warm forwarding rose from +0.45 ms median and +2.45 ms p95 at width one to +35.15 and +83.85 ms at width 24. Even fixed responses show concurrency effects. The local and live machines used different operating systems, Python builds and client libraries, so subtracting the two results would not isolate GPU cost.

## Let the policies decide

Each repeat offered two bursts of 24 one second apart, with 1,040 input tokens and 32 generated tokens per request. The driver primed half the prefixes, splitting those evenly between the original and opposite replica. Admission allowed eight active and eight waiting, with a 150 ms limit on waiting. The [class deadlines](../../experiments/overload.json) start at scheduled release. Rates include time through the last client close or gateway release. Refusals and queue timeouts count against delivery. Latencies and gaps below cover successful live streams only.

![All offered requests by outcome for the five active paths on fixed replies and live replicas](outcomes.png)

| Live path | Valid on time | 429 / 504 | On time/s | First token p50 / p95 (ms) | Completion p95 (ms) | Token gap p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Direct | 144/144 | 0 / 0 | 7.22 | 2,364 / 4,405 | 5,634 | 182 |
| Forward | 144/144 | 0 / 0 | 7.21 | 2,354 / 4,385 | 5,625 | 183 |
| Admit | 24/144 | 72 / 48 | 4.63 | 406 / 653 | 1,819 | 39 |
| Track | 24/144 | 72 / 48 | 4.64 | 404 / 648 | 1,813 | 40 |
| Route | 24/144 | 72 / 48 | 5.08 | 237 / 489 | 1,648 | 39 |

All capped paths admitted the same 24 IDs. Every first-wave slot remained occupied when the second wave arrived. The earliest completion took 1.37 seconds. The 150 ms queue timer expired before a slot opened. With the faster fixed responders the capped paths admitted eight from **each** burst and delivered 48/144 across repeats. Fixed forwarding delivered 144/144 at 33.66/s.

Each live class had 36 offers per path. Direct delivered 36 per class at 1.81/s and forward delivered 36 at 1.80/s. With a cap, routing-class callers got 5, interactive 8, background 5 and offline 6. With placement enabled those rates were 1.06, 1.69, 1.06 and 1.27/s respectively. These counts reflect which callers acquired a slot. The adapter has no class priority. [Per-class counts, work and rates](delivery.csv) · [Every offer](requests.csv)

Route moved 10 of the 24 admitted requests. Relative to Track, full prefix hits rose from 7 to 13, measured prompt computation fell from 17,792 to 11,648 tokens, and both paths produced 768 tokens. Each uncapped path computed 112,896 prompt tokens and generated 4,608. Routing used 1.83 ms of process CPU per offer versus forwarding's 7.18 ms, with far fewer streams to relay. Across all offers, the capped paths spent about 50.2 ms each in the gate on average, including timeouts. Looking only at admitted requests hides those waits.

## Disconnects and measurement limits

- Each environment had 4,320 matched offers, 720 active offers and 60 separate disconnects. Complete framing, usage and token counts establish stream validity. The synthetic prompts have no semantic ground truth.
- Every disconnect closed after one token of a requested 128. All gateway slots and outstanding counts returned to zero. For 48 live proxy probes, release minus the client close timestamp ranged from −0.65 to +0.19 ms, median −0.17 ms. A negative value means the gateway finished while the client was still returning from close. Both servers drained. Counters recorded 31,680 prompt tokens and 60 generated tokens for all 60 live probes. Logs showed **120 additional scheduled decode positions** beyond those counters. Scheduled work and delivered tokens are distinct.
- Two same-zone Oregon L4s ran BF16 Qwen3-4B with vLLM 0.35.0. The client and relay ran as separate processes on the first host. Cache resets and 2,520 priming calls took 144.33 seconds outside the measured intervals, with 1,514,880 additional prompt tokens. [Worker counters](workers.csv) show 1,479,744 measured prompt tokens computed, 1,207,296 reused and 46,140 generated, with zero preemptions.
- All six [scheduler logs](schedules.csv) reconciled the measured work over 24,818 logged iterations including probes. Each omitted the last two positions of the unscored terminal probe. The terminal responses completed. The captures do not establish an exact per-request GPU timeline.

## Cost and cleanup

Both private worker archives passed all 153 file checksums. The source snapshot matched the staged inputs. The local inventory covers 123 files from the complete fixed-response run. An earlier local attempt stopped at a warm-up length check before scoring. The corrected driver used the actual 128-token warm-up length in both environments. Rebuilding the seven tables and two figures produced byte-identical files.

Terraform removed all nine trial resources. AWS confirmed termination of both Oregon `g6.2xlarge` instances and removal of both disks, the temporary security group, cutoff schedules and timer policies. From the first launch to verified cleanup took 36 minutes 42 seconds. Compute, disks and public IPv4 for the pair through verification were an estimated **$1.20** against the approved four-hour estimate of $8.06. Private archives remain and incur separate charges. [Checksums, runtime versions and lifecycle](provenance.json)
