# Phase 2B · Sustained cache pressure and storage tiers

**FP8 helped most when the working set fit in FP8 but spilled out of BF16.** With 24 active 1,024-token prefixes and a fixed 2.53125 GiB KV budget, FP8 delivered 82/99 correct answers within 150 ms, compared with 36/99 for BF16. At 40 prefixes both modes settled at 20% reuse. Restoring from pinned RAM beat recomputation in all 21 paired comparisons. Restoring from local NVMe with checksum verification was slower in all 21.

![Prefix hit rates, reusable block evictions and correct answers per second under pressure, with separate latency plots for vLLM and local snapshot restoration](cache-pressure.png)

## One continuous trace per mode

The trace makes three passes per working set. It revisits one hot record after every four ordinary accesses and injects one-use records after every eight. Each request adds a 32-token suffix and asks for one letter from the record. All three modes produced the same correct letter for every request. This is a simple retrieval test. It cannot establish quality equivalence on long generations.

| KV configuration | Shared tokens reused | Reusable blocks evicted | Measured time | Correct by 150 ms | Correct on time/s |
|---|---:|---:|---:|---:|---:|
| Cache off | 0 | 0 | 60.91 s | 0/360 | 0 |
| BF16 | 137,600 | 3,328 | 43.30 s | 140/360 | 3.23 |
| FP8 | 214,016 | 1,846 | 34.93 s | 209/360 | 5.98 |

The 150 ms objective was set before the run. A sensitivity check at 100 ms gave the same counts. At 200 ms all 360 offers succeeded in every mode. Goodput is the number of correct first tokens within the objective divided by measured wall time across the serial request groups. The timer excludes model initialization, the warm-up and metrics collection. At 24 prefixes the average number of reusable blocks evicted per request fell from 10.48 to 0.55.

| Active prefixes, in order | Offers | BF16 hit rate | FP8 hit rate | BF16 correct on time | FP8 correct on time |
|---|---:|---:|---:|---:|---:|
| 4 | 15 | 73.3% | 73.3% | 11 | 11 |
| 16 | 66 | 67.0% | 72.7% | 48 | 48 |
| 24 | 99 | 34.5% | 82.8% | 36 | 82 |
| 40 | 165 | 20.0% | 33.9% | 33 | 56 |
| 4 again | 15 | 80.0% | 80.0% | 12 | 12 |

At 40 prefixes, FP8 started with 61.8% reuse because some previous records were still resident. Its next two passes each reused 20.0%, matching BF16. Both modes returned to 100% reuse on the last two four-prefix passes. There were no explicit resets during these traces. [Per-pass measurements](sweeps.csv) · [Working-set counters and percentiles](pressure.csv)

### Reconciling cache and scheduler counters

The worker reported an NVIDIA L4 with compute capability 8.9. A device conversion check and the installed vLLM configuration check passed before starting FP8. vLLM 0.35.0 reported 18,432 BF16 slots with FlashAttention and 36,864 FP8 slots with FlashInfer and E4M3 KV. The model weights stayed BF16. No calibration dataset was used. The latency comparison includes the change of attention backend.

Each arm processed 380,160 prompt tokens. The engine scheduled 380,160, 242,560 and 166,144 context tokens for cache-off, BF16 and FP8 respectively. Those counts exactly equal prompt tokens minus local hits. Each request produced its only output token during prefill. The logs and engine counters show **zero extra scheduled tokens and zero active-request preemptions**. These are serial capacity and reuse measurements.

- Every mode saw 70 first uses. Of 290 subsequent accesses, BF16 had 95 full hits, 45 partial hits and 150 complete misses. FP8 had 209 full hits and 81 misses.
- The raw block lifetime histogram advanced by 3,688 events for BF16 and 2,206 for FP8. Inspection of the installed block pool showed that it records recycling before checking for cached hashes. Each serial request leaves one unfinished 32-token tail. Recycling the previous tail, starting with the warm-up, accounts for 360 events per enabled mode.
- Subtracting those tails gives the reusable eviction counts in the table. The reducer independently checks this per pass by tracking full 64-token blocks added since the warm-up against physical capacity, reserving one null block and one partial tail. Neither first uses nor missed requests are treated as eviction counts.

## Local BF16 snapshots

This separate Transformers experiment timed the first-token prediction from device input IDs. The GPU, pinned-memory and instance-store paths used the same immutable prefix KV, then processed a fresh 32-token suffix. Medians are over three matched prefixes per length. The model was loaded before timing. [Transfers, construction and paired timings](tiers.csv)

| Prefix | Recompute | GPU | Pinned RAM | Local NVMe | Direct read alone |
|---:|---:|---:|---:|---:|---:|
| 64 | 47.24 | 45.77 | 45.98 | 59.32 | 6.99 |
| 128 | 49.63 | 48.32 | 48.15 | 73.29 | 13.26 |
| 256 | 62.33 | 50.01 | 49.75 | 100.33 | 25.97 |
| 512 | 111.33 | 52.48 | 53.83 | 153.93 | 51.61 |
| 1,024 | 188.09 | 56.51 | 62.93 | 262.01 | 102.76 |
| 2,048 | 385.61 | 64.00 | 79.57 | 478.44 | 207.61 |
| 4,096 | 904.91 | 83.72 | 118.92 | 1,104.97 | 605.45 |

All times are milliseconds. At 64 tokens the median RAM advantage was only 1.26 ms. No RAM crossover was observed down to 64 tokens. GPU won 20/21 matched comparisons. No direct disk crossover was observed through 4,096. At 4K the median direct read cost 605.45 ms, rising to 986.36 ms with validation and staging before 44.98 ms of host-to-device transfer. A different integrity policy or overlapping I/O could change this result.

**Construction matters.** At 4K the 576 MiB snapshot required median prefix encoding of 857.93 ms, packing of 10.52 ms and device-to-host copy of 45.76 ms. Checksumming and saving a synchronized local copy took another 2,512.16 ms. Treat these as separate costs before reuse. The trial did not assume free construction.

The instance-store experiment used aligned Linux direct reads on a verified local NVMe volume. A fresh container validated and restored one file at each of seven sizes. All 91 predictions, including seven restarts, were correct. Every restored output token matched its full pass. This demonstrates local process restart on the same worker only. There is no evidence for remote durability or recovery after instance termination.

## Serving from host RAM

The pinned vLLM 0.34.0 comparison used native prefix caching and LMCache 0.5.9 with 8 GB of host memory and 256-token chunks. Each of three distinct prefixes per length received a cold request, a second query with the prefix resident and a third after clearing only the GPU cache. The cache-off server recomputed every request. The table gives median client time to first token in milliseconds over loopback HTTP. The GPU column uses the second query on the native server. The three recompute and restore columns use the same third query. [All 135 probes](connector.csv)

| Prefix | Cold LMCache | Native GPU | Cache off | Native after reset | LMCache after reset |
|---:|---:|---:|---:|---:|---:|
| 256 | 61.75 | 44.65 | 59.29 | 58.29 | 55.13 |
| 512 | 91.62 | 45.00 | 89.57 | 88.22 | 58.02 |
| 1,024 | 160.61 | 45.97 | 158.73 | 156.10 | 66.69 |
| 2,048 | 333.67 | 47.52 | 331.33 | 327.94 | 79.59 |
| 4,096 | 670.99 | 50.89 | 677.05 | 665.61 | 105.81 |

The connector beat both recomputation paths on 15/15 restores. The margin over native recomputation was just 3.16 ms at one chunk. At 4K, restoration saved 559.80 ms. Each restore had zero GPU hits, a full external prefix hit and 32 computed tokens. LMCache and vLLM both attributed 23,808 tokens to host hits. Fourteen probes with paired load counters recorded 92 chunks. The first 256-token probe lacked a starting chunk counter. At 4K the median lookup took 3.71 ms and the connector reported 13.19 GB/s load throughput. All 135 answers were correct and matched their cache-off references.

These timings measure a ready server with isolated requests and sufficient RAM. A cold request includes serving the initial prompt. It does not measure when all asynchronous storage work finishes. Neither the reset trial nor the local snapshots measure a saturated host-cache service.

## Replaying the concurrent output changes

All 48 streams in the four selected batches matched their own archived output digests, including all 16 cache-off controls. This reproduced all 13 differences from [Phase 2](../2026-12-09-l4-prefix-cache/report.md). Seven native and six LMCache streams differed from the corresponding full pass. These batches were selected because they contained the 13 differences among 96 original comparisons. The selected subset cannot estimate a new mismatch rate. Every cached prefix in these batches was served from GPU memory, with no external restore. [Paired historical streams and first differing token positions](historical.csv)

The follow-up held the 4K suffix-2 request fixed and generated 32 greedy tokens per stream. Each mode ran two passes, each comprising one solo request and five four-client batches. The companions had equal lengths, shorter unequal lengths, explicit space padding, reversed order or a different prefix. Each cell counts streams whose token IDs changed against the specified reference. [Batch shapes, output digests and scheduler observations](shapes.csv)

| Server | Focal request vs solo | All vs same-build cache off | Second pass vs first |
|---|---:|---:|---:|
| 0.34 off | 10/10 | reference | 0/21 |
| 0.34 native BF16 | 0/10 | 20/42 | 0/21 |
| 0.34 LMCache | 3/10 | 17/42 | 3/21 |
| 0.35 off | 10/10 | reference | 0/21 |
| 0.35 native BF16 | 0/10 | 20/42 | 0/21 |
| 0.35 native FP8 | 10/10 | 22/42 | 0/21 |

**Concurrency alone was sufficient to change the focal output with caching disabled.** Padding and rearranging the companions did not eliminate it. The solo cache-off result agreed with native BF16 in every shape. Both engine builds agreed on all 42 cache-off and all 42 native BF16 streams. Both ran eagerly with a 2,048-token budget per step. The maximum context and sequence limits differed (33,792 and 256 on 0.34 versus 8,448 and 16 on 0.35), as did the runtime builds and KV budgets.

- In the first equal-length wave, both the full pass and native path peaked at four scheduled requests. The full pass used nine prefill steps, six overlapping with decode. Native BF16 needed two, one overlapping. At 32K in the historical replay the full pass peaked at two requests and each cached path at four.
- The three LMCache repeat changes involved the focal request in the ragged, padded and mixed batches. Their prefill schedules also changed. All shape probes on this server hit GPU prefixes. These changes cannot be attributed to a read from host memory.
- FP8 differed from native BF16 on 16/42 streams. All 11 pairs with complete scheduler logs had matching iteration counts and token budgets at each step. The attention backend changed with precision. These synthetic random token streams have no semantic label.

The 0.35 logs ended before the last decode entries of the second mixed batch in all three modes. Those scheduler fields are blank. All client token streams and success counters were complete, as were the scheduler records for pressure and the historical replay. The runner now stops the server before copying logs. That change awaits a future live run. The exact kernel or numerical cause of divergence remains unresolved.

## Interpretation and verification

For the tested model, Qwen3-4B-Instruct-2507, prefer GPU residency for repeated prefixes and consider host RAM when reuse justifies the initial build. The measured local NVMe path was useful for process restart but slower than recomputation. FP8 made a difference near the capacity boundary. Verify output quality on the target task before relying on that gain. The shared gateway's cache policy is unchanged.

The initial invocation failed to create the earlier cache-off server’s settings file under its non-root container user. That arm had made no measurements. We granted write access to fresh, arm-specific files for the remaining comparison servers and reran only the failed arm on the same worker. Both invocations are preserved. Independent restores verified 39 and 15 files against their respective manifests, plus the source archives against their commits. The retry matched the original model configuration, tokenizer digest and runtime versions. Only the launcher changed between the two source commits.

The six CSVs and plot reproduced byte for byte from the restored archives. The private analysis bundle includes 15 MLflow runs, one per mode and working-set segment.

We used one Oregon `g6.2xlarge`. Termination was requested after 39 min 36 s. By 46 min 28 s AWS confirmed the instance had terminated, the root volume was gone and the cutoff schedule was removed. At $0.9776/hour, estimated compute was $0.65 to the termination request or $0.76 counting the full verification interval. Both estimates exclude EBS, public IPv4 and retained S3 storage.

[Experiment contract](../../plans/phase2b-cache-pressure.md) · [Reproduction guide](../../docs/phase2b-cache-pressure.md) · [Provenance and teardown](provenance.json)
