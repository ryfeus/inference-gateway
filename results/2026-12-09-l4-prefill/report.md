# Long-prefill bursts during active decode on one L4

Four streams were generating tokens when four uncached 8,208-token prompts arrived. With a **2,048-token scheduler budget**, the existing streams' p95 time between tokens fell from **1,602 to 463.5 ms** compared with chunking disabled, a **71% reduction**. The arrivals' p95 time to first token (TTFT) was **6.21 s**, within 0.03 s of the disabled control's **6.18 s**. The three-repeat TTFT ranges overlapped. A 512-token budget reduced the p95 gap further to **158 ms** and raised incoming p95 TTFT to **8.59 s**. Quiet streams had roughly **35 ms** p95 gaps.

## What the scheduler budget changed

The primary sweep held eight sequence slots open to four incumbent streams and four simultaneous arrivals. Every incumbent was still streaming when the last arrival delivered its first token in every primary repeat. Each row gives the median of three repeat-level statistics. The quiet control uses the same incumbent requests and projects the same observation window onto their traces. At 512 tokens, all quiet streams finished before the window ended, so their gaps contribute only through their final token. The burst-only control replays the same four long prompts on the idle engine. [Summary data](summary.csv) · [Individual repeats](repeats.csv)

| Chunking | Tokens per iteration | Burst p95 TTFT | Burst-only p95 TTFT | Existing p95 gap | Range of p95 gaps across repeats | Median worst stall |
|---|---:|---:|---:|---:|---:|---:|
| On | 512 | 8.59 s | 8.50 s | 158 ms | 157–162 ms | 163 ms |
| On | 1,024 | 7.07 s | 6.99 s | 264 ms | 263–270 ms | 274 ms |
| On | 2,048 | 6.21 s | 6.21 s | 463.5 ms | 458–479 ms | 471 ms |
| On | 4,096 | 6.49 s | 6.42 s | 903 ms | 902–926 ms | 903 ms |
| On | 8,192 | 6.62 s | 6.55 s | 1,625 ms | 1,612–1,658 ms | 1,625 ms |
| On | 16,384 | 6.62 s | 6.61 s | 3,252 ms | 3,244–3,312 ms | 3,252 ms |
| Off | 16,384 | 6.18 s | 6.14 s | 1,602 ms | 1,594–1,629 ms | 1,602 ms |

![Incoming p95 time to first token versus ongoing p95 time between tokens, labeled by token budget](ttft-vs-tbt.png)

The equal-budget control shows why the chunking flag alone is insufficient. At 16,384, enabling chunking roughly doubled the existing streams' p95 gap. In the second repeat, one incumbent experienced two pauses of about 3.2 s with chunking enabled and four pauses of about 1.6 s with it disabled. At 512 it continued delivering roughly one token every 0.1–0.2 s through the burst. A large budget lets vLLM spend more of a scheduling iteration on incoming prompt tokens before delivering another round of decode tokens. The delivery traces show the pauses directly. They do not identify individual GPU kernel durations.

![Token delivery on the first incumbent stream and first-token arrivals for the four long prompts, aligned at burst release](stream-timeline.png)

The timeline uses the same stream index and the second of three repeats for all three settings. Each row ends when the last incoming prompt delivers its first token. Vertically staggered dots distinguish four individual arrivals.

## What the sequence limit changed

With a 2,048-token budget and four incumbents, increasing the slot limit from four to eight cut p95 burst TTFT from **14.37 to 6.21 s**. At four slots the arrivals had to wait for admission. At eight slots the long prefills shared the GPU with all four decoders, producing a **463.5 ms** p95 gap. At 16 and 32 slots with the same four incumbents, p95 gaps were **472 and 470 ms**.

| Available slots | Existing streams | Incoming p95 TTFT | Existing p95 gap | Quiet p95 gap | Existing streams still active at the last arrival's first token |
|---:|---:|---:|---:|---:|---:|
| 4 | 4 | 14.37 s | 35 ms | 35 ms | 0 |
| 8 | 4 | 6.21 s | 463.5 ms | 35 ms | 4 |
| 16 | 4 | 6.37 s | 472 ms | 35 ms | 4 |
| 32 | 1 | 6.29 s | 468 ms | 34 ms | 1 |
| 32 | 4 | 6.39 s | 470 ms | 35 ms | 4 |
| 32 | 8 | 6.44 s | 474 ms | 36 ms | 8 |
| 32 | 16 | 6.52 s | 475 ms | 38 ms | 16 |
| 32 | 32 | 16.28 s | 45 ms | 45 ms | 0 |

At 32 occupied slots all original streams finished before the **first** arrival delivered a token in each repeat. Some streams still experienced longer pauses. The largest individual delivery gap was 361–384 ms across those three repeats. Slot saturation can preserve most token intervals while shifting seconds of delay to newly arriving users. The counters recorded zero scheduler preemptions throughout.

## Comparison with Phases 1 and 2

The Phase 1 calibration replayed the original 32-output-token requests, vLLM image and 4,096-token context. All **96 of 96** requests succeeded. Throughput was within **1%** of the earlier three-repeat medians. The p95 first-token times were within **5%**. [Phase 1 report](../2026-12-09-l4/report.md) · [Baseline measurements](baselines.csv)

| Prompt length and concurrency | Phase 1 → replay p95 TTFT | Phase 1 → replay output tok/s |
|---|---:|---:|
| 112 tokens, one client | 52.34 → 49.78 ms | 29.61 → 29.66 |
| 112 tokens, four clients | 108.56 → 106.20 ms | 108.47 → 108.85 |
| 1,616 tokens, one client | 263.85 → 256.68 ms | 23.97 → 24.20 |

Phase 2 supplied twelve distinct long inputs, four per repeat. All Phase 3 arrivals matched the corresponding Phase 2 token-ID hashes. For these four concurrent prompts on an otherwise idle engine, the Phase 2 cache-off **median TTFT was 4.19 s**. The Phase 3 burst-only median was **4.23 s at 2,048 tokens** and **3.98 s with chunking disabled**. Phase 2's native and LMCache resident-prefix medians for that workload were 133 and 169 ms. Those faster requests reused prefix state. Phase 3 recomputed every prompt token to isolate scheduler contention. The long-context engine also changed from vLLM 0.34.0 at a 33,792-token context in Phase 2 to vLLM 0.35.0 at 8,448 here. [Phase 2 report](../2026-12-09-l4-prefix-cache/report.md) · [Phase 2 per-group measurements](../2026-12-09-l4-prefix-cache/prefix-cache.csv)

## Measurement and scope

One Oregon g6.2xlarge ran Qwen3-4B-Instruct-2507 in BF16 eager mode on one NVIDIA L4. Each incumbent used a 112-token chat prompt and generated 256 tokens. After every incumbent delivered at least 24 tokens, the harness released four 8,208-token prompts requesting 32 output tokens each. Incumbents had produced 24–27 tokens at release, and the greatest first-to-last dispatch spread for the four arrivals was 5.1 ms. All ten engines reported the requested chunking flag, budget and slot count, with first-come-first-served scheduling and prefix caching disabled. [Benchmark procedure](../../docs/phase3-prefill-contention.md) · [Experiment settings](../../experiments/prefill-contention.json)

The interference window ran from burst release through the last arrival's first token. It includes queue time and full delivery gaps that cross either boundary. P95 time between tokens pools adjacent single-token deliveries from incumbent streams in that window. No mixed-window intervals were excluded for coalescing. The primary repeats contained 24–272 such intervals each. Burst p95 interpolates across four requests per repeat. The three repeats quantify this fixed burst on one warm host. They provide limited evidence about production tail probabilities.

Separate prefill and decode GPUs could let ongoing decoders advance while another GPU processes the long prompts. That design introduces queues and a transfer of KV state between workers. The 8,192-token shared prefix alone represents about 1.125 GiB of BF16 KV per request for this model. This single-GPU run measures the contention that isolation could remove. The network transfer time, throughput and fleet cost would require a separate experiment. [Phase 2 KV sizing](../2026-12-09-l4-prefix-cache/report.md) · [vLLM disaggregated prefilling](https://docs.vllm.ai/en/stable/features/disagg_prefill/)

## Reproduction and archive

Run `make live-phase3` on an authorized lab host. Rebuild the tables and both figures with `uv run --extra trial python benchmarks/prefill_report.py PATH_TO_RUN/out --output OUTPUT_DIR`. The locally regenerated tables matched their archived copies byte for byte.

The consolidated private run `20261209T224121Z-63418473` contains **511 checksum-verified files**, including 17 finished MLflow records. The 114 matrix groups cover 582 incumbent streams and 288 long arrivals, in addition to the 96 Phase 1 calibration requests. All requested token counts matched. The server computed exactly **2,429,088 prompt tokens**, with zero local or external prefix hits. The consolidated checksum manifest SHA-256 is `4a3131cd71d9345e255bfcb1509f34c6620e2aae0ec9b561d7b239e559ec5343`.

The initial eight-slot, 2,048-token attempt stopped before sending requests because the recorder requested an optional metadata field absent from the pinned image. Removing that field preserved all experimental settings. The completed cases from `20261209T220544Z-5eb279a6` were retained, and the missing case ran on the same host after the other cases. The archive preserves the original failure, parent manifest, staged source SHA-256 `e1dec07018962fc774dccfd6196d00d1cc00cf1fe5a33a5556fc770dbd9f3403` and corrected recorder SHA-256 `c35ba5d4dc329ef5e9d395eaadf3e9824bae37eccf752deb1351f5fea6fb5c94`.

## Teardown and compute cost

EC2 launched the single Oregon g6.2xlarge at 1:56:39 p.m. Pacific on December 9, 2026 and accepted termination at 2:44:40 p.m., **48 minutes 1 second** later. At 2:51:29 p.m. EC2 reported the instance terminated, its 220 GiB root volume was gone and the one-time termination schedule had been removed. Terraform reported four temporary resources destroyed. The private S3 archive remains available. At the verified Oregon Linux on-demand rate of $0.9776/hour, the **54 minutes 50 seconds** from launch through cleanup verification bound instance compute at **$0.90**. EBS, public IPv4 and S3 charges are separate.
