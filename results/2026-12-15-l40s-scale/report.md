# Phase 26 · Three single-GPU effects on a larger model

December 15, 2026 · [Design](../../plans/phase26-scale.md) · [Replay](../../docs/phase26-scale.md) · [Evidence and teardown](provenance.json)

**All three predictions held on Qwen3-30B-A3B FP8 on one L40S.** Smaller prefill chunks kept active streams moving but delayed new arrivals. Fetching a cached prefix from host memory beat recomputation at every length, and GPU hits were faster still. A cap on outstanding tokens raised timely delivery from 44 to 57 out of 108. Most of that gain went to short routing requests.

The [registered rule](decisions.csv) required a pooled improvement and at least two of three paired repeats in the predicted direction. All three repeats agreed on every primary comparison. The [paired ratios](ratios.csv) compare policies within each setup. The model architecture, weight precision, GPU and available cache changed together, so these measurements cannot isolate a hardware or model-size effect.

![Ratios on the L4 and L40S. Chunking shortens active gaps but increases the first-token wait. Both cache comparisons reduce latency and both admission measures improve.](scale.png)

The dashed line marks no change. Lower is faster in the two panels on the left. Higher means more timely delivery on the right. The [L4 admission arm](../2026-12-10-l4-overload/report.md) used 49,152 tokens and the scaled L40S arm used 46,512.

## Smaller chunks shortened pauses for active streams

After all four streams had produced at least 24 of their 256 tokens, four 8K prefixes arrived together. A 2,048-token prefill budget reduced the pooled p95 gap between tokens for the active streams by **64.4%**. New arrivals paid for that change. Their p95 time to first token (TTFT) rose **23.5%**, compared with **0.6%** on the L4.

| Budget | Active gap p95 by repeat, ms | Pooled gap, ms | Gap ratio, L40S · L4¹ | Arrival TTFT p95 by repeat, s | Pooled TTFT, s | TTFT ratio, L40S · L4¹ |
|---|---|---:|---|---|---:|---|
| Unchunked | 425, 427, 427 | 426.7 | 1 · 1 | 1.721, 1.728, 1.722 | 1.776 | 1 · 1 |
| 2,048 | 152, 152, 152 | 152.0 | 0.356 · 0.289 | 2.111, 2.129, 2.114 | 2.193 | 1.235 · 1.006 |
| 512 | 69, 73, 72 | 72.3 | 0.169 · 0.099 | 4.215, 4.193, 4.156 | 4.363 | 2.456 · 1.394 |

¹ Each number divides a policy by the unchunked control on the same machine. The [L4 reference](../../experiments/phase26-l4-prefill.csv) pools raw events from the [Phase 3](../2026-12-09-l4-prefill/report.md) archive. The 2,048 budget moved both measures in the same directions on all three paired repeats on each machine.

We counted full gaps between consecutive single-token events intersecting the interval from burst release through the last arrival’s first token. The longer prefill windows supplied more gaps. There were 84 without chunking, 240 at 2,048 and 816 at 512. Without arrivals the same windows yielded p95 gaps of 65–67 ms. With arrivals alone, first-token p95 was 2.394, 2.377 and 4.564 s respectively.

Each mixed arm computed all 99,840 prompt tokens with zero hits or preemptions. Mean engine queue time per request rose from 193 to 321 to 769 ms. All 144 requests across mixed, quiet and solo conditions met the retrospective 12 s first-token and 45 s completion limits. Each mixed arm delivered 12/12 in each class, at 0.215, 0.223 and 0.237 timely streams per second per class through drain.

## GPU hits beat host restores at every tested length

We primed each prefix, then requested a different 16-token suffix and 32 output tokens. The host test cleared the GPU cache between requests. With a resident copy on the GPU, the caller waited **174 ms** for the first token at 32K. Restoring from host memory took **426 ms** and recomputing took **3,750 ms**. Recomputation took 8.8 times as long as restoring at this length. The same ratio on the L4 was 22.9.

| Prefix | GPU median, ms | Host median, ms | Recompute median, ms | GPU / host, L40S · L4 | Host / recompute, L40S · L4 |
|---|---:|---:|---:|---|---|
| 4K | 139.2 | 183.3 | 280.3 | 0.759 · 0.508 | 0.654 · 0.156 |
| 8K | 144.6 | 218.9 | 560.0 | 0.661 · 0.376 | 0.391 · 0.101 |
| 16K | 151.7 | 288.9 | 1,333.2 | 0.525 · 0.273 | 0.217 · 0.067 |
| 32K | 174.0 | 426.0 | 3,750.4 | 0.408 · 0.210 | 0.114 · 0.044 |
| All 12 returns per arm | 148.0 | 255.8 | 947.6 | 0.579 · 0.316 | 0.270 · 0.077 |

The return tokens matched recomputation on all 12 pairs in each reuse arm. GPU and host each reused 184,320 tokens and computed only 192 suffix tokens. With caching off, the engine computed all 184,512. The host counter recorded 720 loaded chunks of 256 tokens, equivalent to 16.875 GiB of BF16 KV data. This byte count follows from the layout. We checked both the external hits and the loads after a separate warm-up transfer.

| Mode | Prime time, s | Prime compute, USD | Return time, s | Timely returns | Returns/s | Instance USD per timely return |
|---|---:|---:|---:|---:|---:|---:|
| GPU | 40.72 | 0.02536 | 24.78 | 12/12 | 0.484 | 0.00129 |
| Host | 41.60 | 0.02591 | 26.92 | 12/12 | 0.446 | 0.00140 |
| Recompute | 41.49 | 0.02584 | 40.72 | 12/12 | 0.295 | 0.00211 |

Times sum serial requests through completion. All 36 primes also met 12/45 s. The [Phase 2 L4 reference](../2026-12-09-l4-prefix-cache/prefix-cache.csv) used different suffix indices for the resident and reset probes. Its first host return lacked a baseline for the loaded-chunk counter. Treat those ratios as historical context. The new comparisons use identical return inputs in all three modes.

## The smaller cap delivered more answers and fewer tokens

The [Phase 5 ramp](../../experiments/overload.json) offered nine requests per class per repeat. Each policy saw the same low, rising, peak and recovery stages over 348 seconds, then drained. We rotated policy order. Both caps allowed four active and four waiting requests, reserving the prompt plus the full output until completion. All refusals were for the token limit. Every admitted request under either cap met both deadlines. The uncapped server finished all 108 and missed 64 deadlines.

| Outstanding tokens | Timely by repeat, each /36 | Timely /108 | Refused | Total seconds | Timely/s | Timely share ratio | Rate ratio |
|---|---|---:|---:|---:|---:|---:|---:|
| Unbounded | 14, 15, 15 | 44 | 0 | 1,542.69 | 0.02852 | 1 | 1 |
| 49,152 | 17, 17, 18 | 52 | 56 | 1,281.71 | 0.04057 | 1.182 | 1.422 |
| 46,512 | 19, 19, 19 | 57 | 51 | 1,281.04 | 0.04450 | 1.295 | 1.560 |
| Historical L4, unbounded | 9, 10, 10 | 29 | 0 | 1,572.94 | 0.01844 | 1 | 1 |
| Historical L4, 49,152 | 17, 18, 17 | 52 | 56 | 1,176.71 | 0.04419 | 1.793 | 2.397 |

Each ratio uses the corresponding uncapped baseline. The L40S scaled cap raised the timely share from 40.7% to 52.8% and the timely rate by 56.0%. No requests were cancelled.

| Class | First / final deadlines, s | Unbounded timely /27 | 49,152 timely /27 | 46,512 timely /27 | Timely/s at 46,512 | USD per timely answer at 46,512 |
|---|---:|---:|---:|---:|---:|---:|
| Routing | 5 / 10 | 10 | 14 | 22 | 0.01717 | 0.03627 |
| Interactive | 12 / 45 | 11 | 12 | 13 | 0.01015 | 0.06137 |
| Background | 30 / 100 | 12 | 12 | 12 | 0.00937 | 0.06649 |
| Offline | 45 / 170 | 11 | 14 | 10 | 0.00781 | 0.07978 |

Against 49,152, the scaled budget gained eight routing and one interactive answer, tied on background and lost four offline answers. A routing job reserves 4,106 tokens and returns ten. An offline job reserves 10,240 and returns 2,048. Which jobs fit depends on what is still running. The second repeat illustrates the risk of relying on totals alone. The scaled cap raised routing delivery from four to nine while interactive delivery fell from five to two.

| Policy | Computed prompt tokens | GPU hits, tokens | Preemptions | Mean engine wait per completion | Pooled p95 first token | Pooled p95 gap | Worst gap |
|---|---:|---:|---:|---:|---:|---:|---:|
| Unbounded | 786,496 | 208,832 | 6 | 49.98 s | 126.34 s | 69.88 ms | 30.41 s |
| 49,152 | 331,040 | 135,904 | 0 | <0.1 ms | 1.41 s | 67.32 ms | 223 ms |
| 46,512 | 306,176 | 168,960 | 0 | <0.1 ms | 1.38 s | 67.42 ms | 222 ms |

First-token and completion times start at scheduled arrival. Latencies describe completed streams. The denominator for timely delivery includes refusals. The uncapped p95 gap looks similar to the capped gaps despite a 30-second interruption. See [per-repeat and pooled tails by class](summary.csv) and [per-group scheduler counters](groups.csv).

### Cost depends on what counts as useful

| Policy | Instance USD | USD per timely answer | Timely output tokens | Timely tokens/s | USD per 1,000 timely tokens |
|---|---:|---:|---:|---:|---:|
| Unbounded | 0.96079 | 0.02184 | 40,416 | 26.20 | 0.02377 |
| 49,152 | 0.79825 | 0.01535 | 47,100 | 36.75 | 0.01695 |
| 46,512 | 0.79783 | 0.01400 | 39,488 | 30.83 | 0.02020 |

The scaled cap saved **35.9% per timely answer** versus uncapped. The original cap saved **16.1% per 1,000 timely output tokens** versus scaled. The second comparison is an additional diagnostic. Only valid streams meeting both deadlines contribute tokens. Instance cost includes elapsed time through drain, including late work. Each class uses that same clock, so its costs overlap.

## Scope and evidence

- **Configuration.** One Oregon `g6e.2xlarge` ran the [pinned model and tokenizer](../../experiments/scale.json) with BF16 KV, eight sequence slots and eager execution. Prefill and admission used vLLM 0.35.0. All three cache modes used vLLM 0.34.0 with LMCache 0.5.9 available. The host tier used 8 GiB of RAM.
- **Capacity.** All seven engines reported 4,544 blocks of 16 tokens. Reserving one null block left 72,688 usable tokens. All original lengths fit. Scaling 49,152 by 72,688 / 76,800 and rounding down to a full block gave 46,512. The denominator is the frozen simulation reference.
- **Validity.** These synthetic workloads measure complete streams with the expected token counts. They do not test semantic accuracy. Across all three policies the output hashes agreed for 26/48 matched prefill inputs and 35/44 ramp inputs completed by every policy. The [request table](offers.csv) includes every refusal and separates the 36 cache primes from 504 other requests. Each of the 108 groups passed its checks.
- **Reproduction.** The local collector reconnected to the same command after SSO expiry. The worker ran once. We verified 748 files against the private manifest, matched the source snapshot and obtained identical CSVs and figure on two offline replays. The final analysis recorded 36 pooled MLflow runs.

## Cost and teardown

The [December 15 preflight](../../plans/phase26-scale.md#december-15-preflight) found the instance type offered in four Oregon zones. The December 14 Linux on-demand rate was $2.24208/hour. The four-hour plan allowed $9.09 for the instance, encrypted 220 GiB gp3 volume and public IPv4 address. The [disk and address rates](../2026-12-14-l4-validation/provenance.json) were $0.08/GiB-month over 720 hours and $0.005/hour.

From the Terraform clock at 21:03:29 UTC until independent verification at 23:04:15 UTC, 2 h 00 min 46 s elapsed. Pricing every component through that final check gives a conservative **$4.58** estimate, rounded up. This excludes private archive charges. Bedrock spend was zero.

After the archive check, Terraform removed the worker, termination schedule, temporary IAM policy and clock. The first follow-up still saw a residual resource. A second check [confirmed termination and zero remaining volumes, schedules, policies or trial state entries](provenance.json). The private archive remains available for replay.
