# Native vLLM and LMCache prefix reuse on one NVIDIA L4

At 32,768 shared tokens, native vLLM returned the first token in **99 ms** with the prefix resident on the GPU. Clearing its GPU cache raised that to **10.72 s**. With an LMCache copy in host RAM, the same post-reset request took **471 ms**. All 12 host-restore probes beat matched full recomputation. The shortest prefix tested was 4,096 tokens, so the experiment does not locate the crossover below 4K.

![Median first-token latency across 4K to 32K shared tokens for native GPU hits, LMCache host restores and full recomputation.](prefix-cache-ttft.png)

## Single-client time to first token

Each cell gives the median across three independent prefixes. A resident request followed a priming request. For the post-reset probe, each cache-enabled mode cleared its GPU prefix index and received the same new suffix as the cache-off control. The last column is the median of three paired cache-off/host-restore ratios. [Per-group timings and counters](prefix-cache.csv)

| Shared prefix | GPU-resident native | GPU-resident LMCache | Post-reset native | Post-reset LMCache | Matched cache-off probe | Host restore speedup |
|---:|---:|---:|---:|---:|---:|---:|
| 4,096 | 55.2 ms | 58.5 ms | 699.6 ms | 108.6 ms | 698.2 ms | 6.41× |
| 8,192 | 59.3 ms | 64.4 ms | 1,571.9 ms | 157.9 ms | 1,560.2 ms | 9.80× |
| 16,384 | 70.6 ms | 75.0 ms | 3,830.3 ms | 258.5 ms | 3,881.9 ms | 15.06× |
| 32,768 | 98.9 ms | 107.9 ms | 10,722.5 ms | 471.2 ms | 10,788.9 ms | 22.97× |

Native GPU residency had the lowest median at every length. At 32K it delivered a 110× median paired speedup over its matched cache-off resident request. LMCache added 9 ms to median resident TTFT at 32K and retained a usable copy through the GPU reset.

## Phase 1 calibration

The original Phase 1 image replayed 32 requests at concurrency one for each prompt length. All 64 succeeded. The historical comparison is the median of three Phase 1 repeats. This replay used one repeat. The long-prefix speedups above use matched long-context controls on the comparison image. [Calibration CSV](calibration.csv) · [Phase 1 report](../2026-12-09-l4/report.md)

| Prompt tokens | Phase 1 p95 TTFT | Replay p95 TTFT | Change | Phase 1 output | Replay output |
|---:|---:|---:|---:|---:|---:|
| 112 | 52.34 ms | 57.45 ms | +9.76% | 29.61 tok/s | 29.58 tok/s |
| 1,616 | 263.85 ms | 260.06 ms | −1.43% | 23.97 tok/s | 24.10 tok/s |

## Evidence for host restoration

All 144 long-context measurement groups passed their cache-tier checks. Every LMCache post-reset probe recorded zero local hits, an external hit for the entire shared prefix, and 16 freshly computed suffix tokens. LMCache’s host-tier counters independently recorded **184,320 hit tokens** and **720 loaded chunks** of 256 tokens across the 12 probes. Each corresponding native probe recomputed its entire prompt.

| Shared prefix | BF16 KV payload | Median connector lookup | Mean transfer rate per probe, median | Derived GPU-stream transfer time |
|---:|---:|---:|---:|---:|
| 4,096 | 0.5625 GiB | 3.10 ms | 13.22 GB/s | 45.7 ms |
| 8,192 | 1.125 GiB | 3.22 ms | 13.32 GB/s | 90.7 ms |
| 16,384 | 2.25 GiB | 3.21 ms | 13.37 GB/s | 180.7 ms |
| 32,768 | 4.50 GiB | 4.86 ms | 13.39 GB/s | 361.0 ms |

Transfer time divides each probe’s theoretical KV bytes by the server’s GPU-stream throughput sample in decimal GB/s. The 4K transfer columns use two repeats with before-and-after histogram samples. All three repeats contribute to its lookup and TTFT columns. TTFT also includes request handling, scheduling, suffix prefill and first-token delivery. [LMCache transfer metric implementation](https://github.com/LMCache/LMCache/blob/v0.5.9/lmcache/v1/mp_observability/subscribers/metrics/l0_l1_throughput.py)

The model requires 147,456 BF16 KV bytes/token. All three engines reported 75,264 slots, equivalent to 10.34 GiB of payload within a 10.44 GiB available KV budget. Phase 1 had the same slot count and a 10.43 GiB budget. LMCache’s highest observed end-of-group host occupancy was 6.40 GiB. Its LRU controller recorded 573 host chunk evictions. All measured groups reported zero request preemptions. The benchmark deliberately cleared GPU residency before each probe and did not measure the GPU’s natural eviction boundary.

## Batching and output agreement

At four concurrent clients sharing a resident 32K prefix, median aggregate output was **2.65 tok/s** with caching disabled, **35.34 tok/s** with native caching and **35.24 tok/s** with LMCache. These are four-request batches, with three independent repeats per size. The sustainable concurrency limit remains unmeasured.

All **72/72 single-client** cached-mode requests produced the same 32 greedy output token IDs as their matched cache-off controls, including every LMCache restoration. At concurrency four, native matched **41/48** and LMCache matched **42/48** cache-off outputs. Six requests produced the same alternative output in both cache-enabled modes. On one more request only native differed. The experiment establishes latency and tier attribution for these batches. It did not isolate the cause of the token differences or evaluate semantic quality.

## Reproduction and archive

The trial ran on one Oregon g6.2xlarge with an NVIDIA L4, 23,034 MiB GPU memory and driver 620.70.10. Calibration used the Phase 1 vLLM 0.35.0 image. All three long-context modes used the same pinned image with vLLM 0.34.0, LMCache 0.5.9, PyTorch 2.14.0+cu130 and CUDA 13.0. They served the same Qwen3-4B-Instruct-2507 revision in BF16 eager mode at 0.85 GPU memory utilization. Each prefix had a unique 16-token suffix per request and 32 generated tokens. LMCache used an 8 GB CPU tier with LRU eviction and 256-token chunks. Model weights were pre-read from EBS before timed requests. The results describe synthetic token-ID workloads on this host. [Benchmark procedure](../../docs/phase2-prefix-cache.md) · [Configuration](../../experiments/prefix-cache.json)

Run `20261209T204720Z-f2e16601` in the private S3 archive contains 609 checksum-verified files, including raw requests, paired Prometheus snapshots, GPU samples, engine logs and five finished MLflow records. The published CSV recomputes host-tier and transfer metrics from those snapshots. Missing counter deltas are blank. The archived source SHA-256 is `5ac1a7f218c7a819dabe5057e5619acb44e07b2170bc60fec1b24def0388781a`. The checksum manifest SHA-256 is `bb8ee188c879bc61781fed7b589d73a45415ac77cd0d2e731197b8235e607046`.

## Teardown

EC2 launched the Oregon host at 12:46:19 p.m. Pacific and accepted the shutdown request at 1:38:09 p.m., 51 minutes 50 seconds later. By 1:45:02 p.m. I verified that the instance was terminated, the 220 GiB root volume had been deleted and the termination schedule was gone. The 58 minutes 43 seconds from launch through verification bound compute at **$0.96** at the verified Oregon rate of $0.9776/hour. Storage, public IPv4 and S3 charges are separate. The private artifact archive remains available.
