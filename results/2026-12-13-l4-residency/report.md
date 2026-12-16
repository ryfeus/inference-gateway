# Phase 17A · Keeping popular prefixes on one L4

**A full cache hit can arrive too late.** After a 48K burst of one-off prefixes, native eviction retained the complete hot prefix on 0 of 9 returns. Scheduled refresh and a benchmark-only GPU hold each retained it on 9 of 9. Every first return missed the five-second first-token deadline. With the hold, the median request had already spent 5.20 seconds waiting to run.

![Full GPU hits, first-token latency after the largest burst and correct on-time answers across the labeled workload](residency.png)

## What improved for callers

The [registered test](../../plans/phase17a-prefix-residency.md#frozen-trial) required positive median paired gains in both useful fraction and useful answers per elapsed second, without reducing delivery to other callers. **Neither intervention passed the delivery test.** The GPU hold recovered two answers in the second repeat, both on the query a quarter second after the first return. The differences across repeats were 0, +2 and 0 out of 45. The median gain was zero percentage points even though the pooled difference was +1.48 points. The median paired rate rose by 0.0135 correct answers/s. Refresh also improved rate slightly, by 0.0067/s, with identical counts in every repeat. [Paired tests](paired.csv)

### Labeled tool lookup

Each row covers the same 135 offers. Times are pooled from scheduled arrival, including queueing. Rates include construction, waiting, internal refresh traffic and drain. The [full table](delivery.csv) separates each repeat, service class and workload and includes stream gaps and device costs.

| Engine and treatment | Hot on time / 54 | Other on time / 81 | Correct on time / 135 | Correct on time/s | Hot p50 / p95 first token, s | Other p50 / p95, s |
|---|---:|---:|---:|---:|---:|---:|
| 0.35 off | 36 | 63 | 99 | 0.408 | 1.56 / 9.20 | 2.84 / 9.49 |
| 0.35 native | 36 | 63 | 99 | 0.435 | 0.50 / 6.75 | 2.37 / 8.81 |
| 0.35 refresh | 36 | 63 | 99 | 0.442 | 0.28 / 5.81 | 2.56 / 9.23 |
| 0.35 GPU hold | 38 | 63 | 101 | 0.458 | 0.20 / 5.33 | 2.37 / 8.83 |
| 0.34 off | 36 | 63 | 99 | 0.414 | 1.54 / 8.54 | 2.71 / 9.10 |
| 0.34 native | 36 | 63 | 99 | 0.436 | 0.51 / 6.67 | 2.35 / 8.80 |
| 0.34 LMCache MP | 36 | 63 | 99 | 0.435 | 0.22 / 6.70 | 2.39 / 8.82 |

All 54 hot answers were correct in each arm. The same 18 one-off requests with 16,384-token prefixes failed the first-letter test, including both cache-off controls. Every labeled output sequence matched its same-build cache-off reference. All 63 correct one-off answers met both deadlines. The two extra hot answers with the hold reached first token in 4.974 and 4.996 seconds. Small timing changes could move either across the deadline. [Individual hot queries](hot.csv)

### Residency and cost

The pinned model was Qwen3-4B-Instruct-2507 in BF16. Each engine had 513 GPU blocks of 64 tokens including one null block. A serial FIFO let us count exact service, partial hits and removals without concurrent batch variation. It also exposed the queue penalty of long prompts. Each seed exercised 2K, 4K and 8K hot keys with separate cold starts, a warm read and gaps filled by 4K, 28K and 48K of new prefixes. One-off prompts and hot queries each added a 32-token suffix.

- **Native eviction** removed 8,463 reusable GPU blocks over the nine labeled segments. This counts successful removals from the hash index. Recycling a partial tail does not count. Active-request preemptions were zero.
- **Refresh** consumed 27 additional requests, 129,888 prompt tokens, 1,248 computed prefill tokens and 27 generated tokens. They occupied the serial server for 1.36 seconds, about 1.35 sampled GPU-busy seconds. Reusable evictions fell to 7,599. Median first-token latency on the first return after the largest burst fell from 5.88 to 5.72 seconds. Other traffic's pooled p95 rose by about 0.43 seconds. This schedule offers best-effort protection.
- **GPU hold** reserved 32, 64 or 128 full blocks inside a modified [vLLM block pool](https://github.com/vllm-project/vllm/blob/v0.35.0/vllm/v1/core/block_pool.py). That removed up to a quarter of usable capacity from eviction. The observer checked each hash and reference count at drain. All 12 segments including public replay returned to 512 free blocks and passed a cold read after release and reset. There were 7,593 reusable evictions in the labeled workload. The first return after the largest burst took a median 5.25 seconds. This measured lifetime applies only to the instrumented engine on this host.
- **Host storage** restored six partial GPU misses at the 28K stage and none of the nine first returns at 48K. With 4,032 local tokens, a 4K key needed another 64 and an 8K key needed 4,160. The [MP connector](https://github.com/LMCache/LMCache/blob/v0.5.9/lmcache/integration/vllm/lmcache_mp_connector.py) starts reads at whole 256-token chunks. Each read overlapped 192 local tokens. The 54 loaded chunks covered 13,824 tokens, of which 12,672 were additional. Host counters reported 1,781 L1 evictions over the labeled segments. [Segment balances](segments.csv)

The installed LMCache 0.5.9 MP server returned HTTP 404 on the controller pin request and listed no pin route. The [documented controller operation](https://docs.lmcache.ai/kv_cache_management/pin.html) targets the legacy in-process connector. The MP condition used an unprotected 8 GB LRU host tier. The default transport rejected a fixed GPU memory budget before scoring. A retry with legacy CUDA IPC preserved the byte budget. The matching 0.34 cache-off arm ran separately on the same L4.

## Public tool-agent replay

Every arm completed **81/81 structurally valid streams and 18/81 on time**, all 18 from the 60 other requests. None of the 21 hot requests met both deadlines. The first 27 [Mooncake FAST’25 tool-agent arrivals](https://github.com/kvcache-ai/Mooncake/blob/f6efa278f3378df138c344f24754ace021e0f8e4/FAST25-release/README.md) form two bursts at 0 and 3 seconds. Each repeat used different synthetic token IDs preserving shared leading blocks. Inputs were capped at 16,384 tokens and outputs at 16. These are the same arrivals under three seeds. They cannot estimate performance across independent trace windows or measure semantic correctness. Source credit goes to Qin et al., [FAST ’25](https://www.usenix.org/conference/fast25/presentation/qin).

| Treatment | Valid on time/s | Pooled p95 first token, s | Exact outputs matching same-build off / 81 |
|---|---:|---:|---:|
| 0.35 off | 0.108 | 50.57 | 81 |
| 0.35 native | 0.128 | 43.00 | 74 |
| 0.35 refresh | 0.125 | 43.89 | 74 |
| 0.35 GPU hold | 0.132 | 41.48 | 75 |
| 0.34 off | 0.111 | 49.01 | 81 |
| 0.34 native | 0.128 | 43.03 | 74 |
| 0.34 LMCache MP | 0.129 | 42.60 | 75 |

The hold saved 26,880 computed tokens versus native 0.35. Refresh added three internal reads, 18,435 prompt tokens and 0.13 seconds of service. The MP arm restored 8,448 tokens from 33 chunks. Output differences on synthetic IDs remain visible even though all streams passed structural checks.

## Evidence boundaries

All 1,512 logical offers and 30 refresh calls reconciled with usage and independent source and generation counters. The [scheduler audit](schedules.csv) matches every available iteration in order. Three 0.35 logs ended two decode positions early on the final public request. The hold log lacked the last two prefill chunks of its unscored cold probe, 2,869 positions. Probe usage and the pool observer verified the reset independently. All 0.34 logs were complete. Keep those gaps separate from preemption or extra computation.

This single-host trial exercised a serial queue, short answers and one fixed workload order. It does not establish a replica policy or uninterrupted residency during worker replacement. [Replay and recovery](../../docs/phase17a-residency.md) · [Provenance and teardown](provenance.json)
