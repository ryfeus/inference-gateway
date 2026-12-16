# Native vLLM prefix caching and LMCache on one L4

The [completed L4 trial](../results/2026-12-09-l4-prefix-cache/report.md) includes measured timings, cache-tier evidence and batched output differences.

## Phase 1 reference

The original Qwen3-4B-Instruct-2507 run used vLLM 0.35.0, BF16, eager execution, a 4,096-token context and disabled prefix caching. Across its 26 measured groups, the archived request traces report 670,720 input and 26,624 output tokens. The engine counters advanced by 670,720 computed prefill tokens, with zero local hits, external hits or preemptions. The short and long controls each used 32 requests and three repeats. [Phase 1 report and configuration](../results/2026-12-09-l4/report.md)

| Input tokens | Concurrency | Median of repeat p95 TTFT | Median output throughput |
|---:|---:|---:|---:|
| 112 | 1 | 52.34 ms | 29.61 tokens/s |
| 1,616 | 1 | 263.85 ms | 23.97 tokens/s |

The pinned model has 36 layers, 8 KV heads and 128 elements per head. Each BF16 key and value occupies two bytes per element, giving 147,456 bytes/token. Phase 1 exposed 1,176 GPU blocks of 64 tokens, or 75,264 slots. Their theoretical payload is 10.34 GiB against the measured 10.43 GiB available KV budget. A 32,768-token prefix alone needs 4.50 GiB. Pool capacity describes the allocation available to both active requests and reusable prefixes. [Pinned model configuration](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507/blob/cdbee75f17c01a7cc42f958dc650907174af0554/config.json)

## First Phase 2 trial

Use an authorized Oregon lab host and run `make live-phase2`. The original vLLM image first replays the two historical concurrency-one groups. The long-context trial runs all three modes in the same digest-pinned LMCache distribution, capturing its actual vLLM, LMCache, Python, PyTorch and CUDA versions. The native and cache-disabled engines in this image provide matched controls for any software differences from Phase 1. The direct completions endpoint receives token IDs so the benchmark can specify exact boundaries. [Trial settings](../experiments/prefix-cache.json) · [Image digest](../serving/phase2.env)

| Condition | Cache off | Native vLLM | vLLM with LMCache |
|---|---|---|---|
| First request with a fresh prefix | Full prefill | Full prefill, populate GPU | Full prefill, populate GPU and host |
| Reuse with a new suffix, one or four clients | Full prefill | GPU hit | GPU hit |
| Single probe after clearing GPU prefixes | Full prefill | Recompute | Restore aligned chunks from host RAM |

Each repeat uses a new deterministic prefix at 4,096, 8,192, 16,384 and 32,768 tokens, a 16-token suffix unique to each request and 32 greedy output tokens. The context limit is 33,792. The LMCache server and its explicitly selected multiprocess connector share one container with an 8 GB LRU host tier and 256-token chunks. Only the HTTP ports mapped to host loopback are needed by the runner. [LMCache connector compatibility](https://docs.lmcache.ai/getting_started/compatibility.html) · [vLLM GPU reset API](https://docs.vllm.ai/en/stable/api/vllm/entrypoints/serve/dev/cache/api_router/)

The runner saves raw SSE token events, per-stage Prometheus snapshots, engine logs, GPU samples, calibration deltas, a per-group CSV and a Markdown report under `.lab/<run>/out/`. Compare the same stage, prefix, suffix and repeat across modes. The report checks the full shared-prefix hit count and remaining computed tokens before publishing a speedup. The probe measures end-to-end TTFT after a deliberate GPU cache reset. Compare it with the cache-off probe to see whether restoration beats recomputation at each tested length. The CSV reports mean connector lookup latency, GPU-stream load throughput, and cumulative DMA time when their counters are available. Client TTFT also includes scheduling, lookup, remaining prefill and delivery.

Concurrency four exercises reuse within a batch. A controlled reset measures loss of residency. [Phase 2B](phase2b-cache-pressure.md) covers natural eviction, FP8 and local NVMe. Maximum sustainable concurrency and remote persistence remain open.
