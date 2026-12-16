# Phase 10 · SGLang and vLLM on an NVIDIA L4

[Matched workloads](../../plans/phase10-sglang.md) · [Reproduction guide](../../docs/phase10-sglang.md) · [Provenance](provenance.json)

**HiCache was most useful when the prefixes fit in RAM and spilled off the GPU.** It served all 290 repeat queries within 150 ms. SGLang with GPU caching alone met that target on 96 of 360 offers, compared with 140 for vLLM. For concurrent generation, mixing prefill and decode reduced SGLang's p95 token gap from 7.56 s to 633 ms. For routing, vLLM priority met 17 of 18 deadlines and SGLang priority met 14. Both missed every offline deadline.

These findings support testing HiCache on repeated, immutable records. Keep vLLM as the gateway baseline for now. The priority results vary across repeats and the longer generations lack quality labels.

![Cache reuse and on-time delivery by working set, incumbent token gaps and incoming latency, and first-token latency by scheduling policy and service class](sglang-comparison.png)

## How much does the host tier buy?

Each server received the same 360 requests in the [Phase 2B trace](../2026-12-11-l4-cache-pressure/report.md). Every request supplied a 1,024-token record and a 32-token question. All four paths returned identical correct single-token answers. The 150 ms target includes client-observed time to the first token. No cache reset interrupted this trace.

| Path | GPU tokens reused | Host tokens reused | Repeat misses | Correct by 150 ms | Elapsed | Correct on time/s |
|---|---:|---:|---:|---:|---:|---:|
| vLLM cache off | 0 | 0 | 290 | 0/360 | 60.91 s | 0 |
| vLLM native | 137,600 | 0 | 150 | 140/360 | 43.30 s | 3.23 |
| SGLang GPU | 97,280 | 0 | 195 | 96/360 | 49.09 s | 1.96 |
| SGLang HiCache | 97,280 | 199,680 | 0 | 290/360 | 25.73 s | 11.27 |

All three caching configurations had 18,432 BF16 device slots and 64-token pages or blocks. HiCache added 8 GiB of host capacity. The timed windows include all 70 first uses and all 290 revisits. They exclude server startup, a short warm-up and metrics scrapes. [Working-set summary](pressure.csv) · [Per-request measurements](pressure-pairs.csv)

| Active prefixes in trace order | vLLM native reuse | SGLang GPU reuse | SGLang GPU + host reuse |
|---|---:|---:|---:|
| 4 | 73.3% | 73.3% | 73.3% |
| 16 | 67.0% | 27.3% | 72.7% |
| 24 | 34.5% | 21.2% | 82.8% |
| 40 | 20.0% | 20.0% | 81.2% |
| 4 again | 80.0% | 80.0% | 100.0% |

**Partial hits explain the difference in repeat misses.** Both GPU-only paths fully reused 95 prefixes. vLLM also retained usable leading blocks on 45 requests. SGLang on this trace either matched all 1,024 shared tokens or none. One cold request also met the deadline on SGLang GPU alone, bringing its total to 96. Both SGLang configurations freed 254,208 device token slots through eviction. HiCache supplied all 195 missing prefixes from RAM. Its per-request tier counts reconcile with the server's source-specific counters. Neither configuration reported a retraction.

The prefixes diverge in the first page. vLLM manages independently hashed blocks, while the SGLang [unified radix cache](https://github.com/sgl-project/sglang/blob/v1.0.0/python/sglang/srt/mem_cache/unified_cache/components/full.py) selects tree nodes for eviction. An unbranched path can span multiple pages. This is consistent with the observed granularity. It does not isolate eviction policy from allocator and backend differences.

### Checking a restore directly

Three matched 4,096-token records received a cold query, a new query while resident and a third query after loss of GPU residency. All 45 measured answers matched the uncached control. Times are median milliseconds to first token. [Stage timings and actual tier hits](restores.csv)

| Path | Cold | Second query | After displacement or reset | Host hit tokens across final queries |
|---|---:|---:|---:|---:|
| vLLM 0.34 cache off | 673.40 | 676.53 | 677.05 | 0 |
| vLLM 0.34 native | 672.41 | 50.89 | 665.61 | 0 |
| vLLM 0.34 LMCache | 670.99 | 54.62 | 105.81 | 12,288 |
| SGLang GPU | 776.76 | 55.70 | 779.68 | 0 |
| SGLang HiCache | 778.66 | 56.08 | 77.96 | 12,288 |

The SGLang trial displaced each record with five distinct 4K prompts. All final probes had zero GPU hits. The [earlier LMCache trial](../2026-12-11-l4-cache-pressure/report.md#serving-from-host-ram) explicitly cleared the GPU cache, used 256-token chunks and had 75,264 GPU slots. Each host path beat its own recomputation control. A head-to-head ranking of connector implementations would require the same eviction method, cache capacity, runtime and timing boundaries. The host tier could accommodate this trace. It provides no evidence about host saturation or persistence across restarts.

## Can decoding continue during a prefill burst?

Four incumbent streams generated 256 tokens each from the [Phase 3 short chat prompts](../2026-12-09-l4-prefill/report.md). Once each delivered at least 24 tokens, four requests with 8,208 input IDs and 32 requested outputs arrived together. All three configurations disabled prefix reuse, exposed eight slots and reported 76,800 device token slots. Each cell is the median of three repeat-level statistics. [Repeat measurements](prefill.csv) · [Matched streams](prefill-pairs.csv)

| Server | Quiet p95 gap | Burst p95 gap | Worst gap | Incoming p95 first token | Same arrivals on idle GPU |
|---|---:|---:|---:|---:|---:|
| vLLM | 35 ms | 464 ms | 471 ms | 6.21 s | 6.21 s |
| SGLang separate batches | 35 ms | 7,558 ms | 7,558 ms | 7.33 s | 7.33 s |
| SGLang mixed batches | 35 ms | 633 ms | 644 ms | 7.73 s | 7.65 s |

**Chunking alone left a long pause.** With separate batches, SGLang processed successive prefill chunks before advancing the incumbent decoders. Each interference window contained just 12 single-token intervals across the four incumbent streams, including one long stall per stream. Enabling mixed batches let those streams advance during prefill. The p95 gap fell by 92%, at a cost of 0.41 s in p95 first-token latency for new arrivals. SGLang's mixed p95 gaps ranged from 628 to 638 ms across repeats. vLLM's ranged from 458 to 479 ms.

The clients released the four arrivals within 2.7 ms of one another. Each incumbent was still active when the last arrival received its first token. No mixed-window gap was excluded for coalescing. No retractions or preemptions were recorded in these windows. The time window includes gaps that cross either boundary. The p95 of four arrivals per repeat describes this fixed burst and has limited precision for production tails.

The SGLang settings limit prefill chunks to 2,048 tokens. Enabling mixed batches allows decode work in those steps. vLLM schedules decode and prefill against a 2,048-token total budget. The engines also use different attention backends. The within-SGLang contrast isolates the mixing flag more closely than a cross-engine comparison does.

Across quiet, burst-only and combined runs, 32/48 output sequences with separate batches and 27/48 with mixed batches differed from vLLM. The short prompts match on message digest and 112-token length. The long prompts match on input IDs. These prompts have no scored answer.

## Who gets the first token on time?

Each policy received the same three [Phase 4 traces](../2026-12-09-l4-scheduling/report.md). Each repeat released 24 requests in three waves on a fixed clock, half with seeded prefixes and half cold. The deadlines below start at scheduled arrival and include queue time. The counts cover all 72 offers per policy. The rate is the median across repeats, each generating 21,492 tokens. [All offers](offers.csv) · [Repeat timings](scheduling.csv)

| Policy | Routing ≤5 s | Interactive ≤12 s | Background ≤30 s | Offline ≤45 s | Total on time | Waited >30 s | Output tokens/s |
|---|---:|---:|---:|---:|---:|---:|---:|
| vLLM prefix | 2/18 | 7/18 | 9/18 | 9/18 | 27/72 | 44 | 68.55 |
| SGLang longest prefix | 0/18 | 9/18 | 10/18 | 7/18 | 26/72 | 44 | 72.10 |
| vLLM priority | 17/18 | 18/18 | 6/18 | 0/18 | 41/72 | 30 | 71.52 |
| SGLang priority | 14/18 | 18/18 | 9/18 | 0/18 | 41/72 | 27 | 74.57 |

**Priority moved the longest waits to offline work.** Under both priority policies every offline request waited more than 30 seconds. SGLang met three more background deadlines and three fewer routing deadlines than vLLM. The same total conceals that trade-off.

The figure and the first four columns below follow Phase 4, taking the median of three repeat-level p95 first-token times. Each repeat has only six requests per class. The final column pools all 18 routing requests before computing p95. All values are seconds. [Class measurements](classes.csv)

| Policy | Routing | Interactive | Background | Offline | Pooled routing p95 |
|---|---:|---:|---:|---:|---:|
| vLLM prefix | 192.01 | 191.92 | 174.34 | 184.97 | 198.42 |
| SGLang longest prefix | 172.14 | 172.02 | 157.71 | 177.29 | 180.12 |
| vLLM priority | 4.83 | 7.82 | 61.44 | 161.41 | 4.92 |
| SGLang priority | 2.94 | 7.50 | 93.48 | 151.95 | 6.36 |

SGLang priority routing p95 was 2.85, 6.55 and 2.94 s in trace order. All four misses came in the second repeat. The median hides this burst of misses. vLLM priority missed once, at 5.02 s.

**Prefix scheduling favored seeded requests.** SGLang's longest-prefix match (LPM) reused all 230,400 available seeded tokens. Its median first-token times were 6.92 s for seeded requests and 154.18 s for cold requests. vLLM reused 230,336 tokens, with medians of 5.07 and 145.70 s. Priority reused fewer tokens on each engine, 207,872 for SGLang and 206,400 for vLLM.

SGLang [ranks waiting requests by radix match](https://github.com/sgl-project/sglang/blob/v1.0.0/python/sglang/srt/managers/schedule_policy.py). The vLLM control uses a 32-request cache-aware admission window with a zero threshold. Both priority configurations serve smaller numeric values first. SGLang enabled priority on its FCFS scheduler and allowed preemption on a strict priority difference. Both SGLang policies used mixed batches. All four paths had eight slots, 76,800 device tokens and an 18,432-token context limit. SGLang flushed and primed the same process before each repeat. vLLM started a new process per repeat.

SGLang reported one retraction of a background request in each priority repeat. Its metrics endpoint omitted the retraction counter, so the table leaves that delta blank and uses final request metadata. vLLM recorded six priority preemptions. The engines define these events separately. Neither prefix policy reported any. Output IDs differed from the paired vLLM streams on 6/72 LPM and 4/72 priority requests. These synthetic requests measure latency and reproducibility. They have no semantic answer key.

## Scope and verification

Six SGLang 1.0.0 configurations ran sequentially on one Oregon `g6.2xlarge`. The controls come from archived vLLM 0.35.0 trials on the same instance type, with vLLM 0.34 used only for the separate 4K connector comparison. All trials used the pinned Qwen3-4B-Instruct-2507 revision, BF16 and greedy decoding. SGLang used Triton attention and native incremental streaming. The vLLM client used OpenAI-compatible streaming, and the pressure and prefill server logs confirm FlashAttention. Client timings include local protocol overhead. Differences between engines can reflect those choices and run-to-run variation.

The collector resumed after AWS sign-in expired. It retrieved the original measurements without repeating a trial. All 337 files matched the worker manifest and the archived source matched the run commit. The reducer verified all four control manifests, input pairings, server settings and stream lengths. A second reduction reproduced the eight CSVs and figure byte for byte. The [provenance record](provenance.json) includes build pins, archive digests and the worker lifecycle.

The last GPU sample came 56 minutes 43 seconds after launch. Collection and verification added 51 minutes 24 seconds, including the authentication delay. We requested termination after 1 hour 48 minutes and verified termination, root volume deletion and cutoff removal after 1 hour 55 minutes. Estimated compute through the termination request was **$1.76** at $0.9776/hour. This excludes EBS, public IPv4 and retained S3 storage.
