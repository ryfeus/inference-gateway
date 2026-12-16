# Phase 11 · Unified inference gateway on one L4

**The gateway preserved all 668 matched choices. Admission changed who received an answer.** At four requests per wave, registered state delivered 88 of 96 correct answers on time on both paths. At 24, the gateway improved total correct on-time delivery from 46 to 64, while urgent delivery fell from 43 to 20 of 48. The default urgent pool is too small for this burst pattern.

## Direct and gateway results

Each cell below reads **direct → gateway**. The delivery column counts correct answers within the deadline out of 96 offers. Rates use elapsed question time and exclude registration. Rejection counts include HTTP 429 and 503. No measured request returned 504.

| Engine | Wave | Correct on time | Correct on time/s | Rejected | Matched pairs | Median added ms |
|---|---:|---:|---:|---:|---:|---:|
| Native Decider | 1 | 88 → 88 | 6.03 → 5.97 | 0 → 0 | 96 | +1.86 |
| Native Decider | 4 | 79 → 79 | 5.39 → 5.37 | 0 → 0 | 96 | +2.70 |
| Native Decider | 24 | 15 → 13 | 1.02 → 3.01 | 0 → 64 | 32 | −34.68 |
| Registered state | 1 | 88 → 88 | 15.28 → 14.89 | 0 → 0 | 96 | +1.58 |
| Registered state | 4 | 88 → 88 | 22.63 → 20.44 | 0 → 0 | 96 | +2.30 |
| Registered state | 24 | 46 → 64 | 24.36 → 20.70 | 44 → 24 | 28 | −14.63 |
| Streamed Qwen | 1 | 88 → 88 | 3.87 → 3.88 | 0 → 0 | 96 | −0.05 |
| Streamed Qwen | 4 | 40 → 40 | 2.41 → 2.40 | 0 → 0 | 96 | +0.85 |
| Streamed Qwen | 24 | 9 → 12 | 0.59 → 2.51 | 0 → 64 | 32 | −831.45 |

![Correct on-time delivery and rejection rates by engine and wave size](gateway.png)

## What changed under overload

Each 24-request state wave released twelve urgent and twelve regular questions. The default gateway allowed **three active and three waiting urgent calls**, plus six active and six waiting regular calls. A full class could not borrow from another. The backend used the Phase 8.6 cache-aware policy, 12 queue positions, a 650 ms estimated-work cap and three reserved urgent positions. These are separate admission decisions.

| Registered state, wave of 24 | Offered | HTTP 429 | HTTP 503 | On time | Correct on time |
|---|---:|---:|---:|---:|---:|
| Direct, 500 ms | 48 | 0 | 0 | 47 | 43 |
| Gateway, 500 ms | 48 | 24 | 0 | 24 | 20 |
| Direct, 1,000 ms | 48 | 0 | 44 | 4 | 3 |
| Gateway, 1,000 ms | 48 | 0 | 0 | 48 | 44 |

Across both classes the gateway delivered 64 correct answers on time versus 46 direct. Its 24 refusals all fell on urgent calls. Direct admission rejected 44 regular calls at the backend. For workloads prioritizing the 500 ms class, size the urgent pool against the burst distribution and measure each class separately before adopting this configuration. A gateway slot cannot protect a request already refused at the front door.

Native Decider illustrates a different risk. At width 24, rejecting 64 offers shortened two passes from 14.72 to 4.32 s and raised correct on-time answers per second from 1.02 to 3.01. Only 13 offers succeeded on time and correctly, down from 15. The next wave starts once the previous one drains, so shedding work also accelerates releases.

### Registration and reuse

Each state pass paid for 14 new GPU registrations before any timed questions and deleted all handles afterward. Across the two four-request passes, direct registration took 3.88 s and gateway registration took 3.91 s. With warmed states the gateway returned 20.44 correct on-time answers/s. Counting registration time reduced this to 10.71/s, compared with 11.32/s direct. At width 24 the cold-inclusive rates were 9.09/s through the gateway and 7.96/s direct. Registration time is added to elapsed time only. Individual question clocks begin at wave release. Cleanup and model startup are excluded. The [summary](summary.csv) includes median registration and deletion times.

## Latency and prediction stability

At width one the 95th percentile of paired completion-time differences was +5.32 ms for native Decider, +2.57 ms for registered state and +3.48 ms for streamed chat. The median paired difference in time to first nonempty chat content was +0.20 ms. At width four the native p95 difference reached +244.16 ms despite both paths meeting the latency objective on 87/96 offers. The two paths need not finish requests within a wave in the same order.

All 224 paired native Decider outputs had identical probability vectors. Registered-state serial results also matched exactly. At width four, 16/96 matched state vectors changed with a maximum absolute candidate difference of 0.0055. At width 24, 22/28 changed by up to 0.0095. Repeating the gateway path alone at width 24 changed 11/34 vectors by up to 0.0184. Batching can differ even on the same route. The trial cannot attribute these shifts to a particular kernel or to forwarding alone.

The 224 paired chat outputs matched byte for byte after assembling content deltas. All 512 completed streams produced a valid answer code and a final completion marker. At width four, both paths missed the 500 ms objective for all 48 short-deadline chat offers. Every one of the other 48 finished within 1,000 ms, with 40 correct.

## Verification and cost

One Oregon `g6.2xlarge` ran all three engines. AWS recorded the termination request after 23 min 7 s. The instance was terminated, root volume deleted and cutoff removed within 29 min 48 s of launch. At $0.9776 per hour, compute through the termination request was approximately $0.38. Using the entire verification interval gives $0.49. Both estimates exclude EBS, IPv4 and retained artifacts.

Local verification passed all 62 tests, the package build and Terraform checks. The six gateway TCP tests also passed three additional consecutive runs. A second reduction of the restored archive reproduced all five CSV files and the chart byte for byte. The private tracking database contains 36 finished MLflow runs.

## Archive integrity

The original manifest captured the first 221 bytes of the gateway log. Uvicorn subsequently appended three shutdown lines. The collector flagged this mismatch. The other 16 files, including all measurements, matched their original digests. After shutdown a second manifest was read from the same worker, archived separately and verified against all 17 files restored from private storage. The staged source also matched the runtime commit. The launcher now waits for both log writers before hashing. Three local shutdown checks reproduced stable digests. This cleanup change was tested locally after the GPU run.

The [provenance](provenance.json) records both manifest hashes. For this historical run, retrieve the closed manifest under the private archive key `runs/analysis-phase11/<closed_manifest_sha256>.sha256`. Check its own digest first, then run `shasum -a 256 -c /path/to/closed.sha256` from the restored output directory. The original manifest is retained unchanged.

## How to read the comparison

The [replay](../../benchmarks/gateway_trial.py) uses the eight held-out agents and 48 labeled decisions from the [constructed Phase 9C fixture](../../experiments/agent-replay-v1.json). It preserves cumulative evidence, the action catalog, acceptable labels and 500 or 1,000 ms objectives. It replaces the original arrival gaps and withdrawals with synchronized waves. These are drained bursts, so the rates do not estimate sustainable open-loop capacity.

- Run native Decider, the registered-state Decider and Qwen3-4B-Instruct-2507 sequentially on one L4. Use two warm-up questions per path and engine, then direct followed by gateway and gateway followed by direct at each width. This gives 36 measured passes, 1,728 offers and 168 cold registrations. The two passes reuse the same examples.
- Submit native choice requests and registered bucketed questions with the same candidates. For Qwen, request a single answer code through streaming chat with greedy decoding, an eight-token limit and prefix caching disabled. Score the stripped answer as an exact code. Require a final SSE completion marker and measure first nonempty content. These are short labeled chat responses. Long generation and combined GPU residency were outside this run.
- Start latency at shared wave release. Count every offer in attainment. Goodput divides correct answers within the objective by total wall time across passes. Each class uses the same elapsed time. The objectives are scored after delivery, separately from gateway and backend timeouts. No client retries.
- Compare only matched completions for latency and prediction deltas. Use the median and nearest-rank p95 of gateway minus direct elapsed milliseconds. In heavy load, scheduling, different admission decisions and different positions within a wave can dominate the transport cost. Negative deltas on the surviving subset do not imply a faster proxy.
- The gateway and each backend use loopback HTTP. The GPU trial ran in one trust scope. CPU socket tests cover mixed traffic, multiple owners, restart, expiry, timeouts and disconnects. Native GPU work can drain after disconnection. See the [trust boundary](../../docs/phase11-gateway.md).

[Per-pass data](runs.csv) · [All offers by objective](classes.csv) · [Matched completions](pairs.csv) · [Within-route repeats](repeatability.csv) · [Runtime, archive checksums and teardown](provenance.json) · [Reproduction commands](../../docs/replay.md#phase-11-unified-inference-gateway)
