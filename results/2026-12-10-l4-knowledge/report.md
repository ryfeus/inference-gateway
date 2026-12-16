# Knowledge caching on one L4

A fixed knowledge pack improved first-token latency once the pack was resident. At one client, median time to first token (TTFT) fell from **217 to 85 ms** on Qwen3 and from **275 to 129 ms** on Qwen3.5 compared with seeded retrieval-augmented generation (RAG). Cold packs had roughly twice the first-token latency of cold retrieval prompts. Across both models and both methods, **1,296 of 1,296** native responses gave the exact answer within both interactive deadlines. Independently restored Qwen3 document KV reproduced the full-forward token output on **39 of 72** matched trials. [QA groups](qa-groups.csv) · [Paired document results](document-restore.csv)

## Native serving, quality and concurrency

The benchmark covers 12 synthetic field-guide entries, three districts and 27 questions. Each method receives the district as request metadata. BM25 selects two of its four authorized entries per question. Stable packs keep all four entries in station-name order. Each group asks every question once. Three repeats rotate question order. The cold runs reset before each question. Seeded runs prime individual documents for RAG or whole districts for packs with a held-out suffix, then permit hits from earlier requests within the group. Native goodput counts exact answers delivered within the Phase 5 interactive limits of 12 seconds to first token and 45 seconds to completion. Timing includes retrieval, prompt construction and inference. Cold timing excludes the between-request engine reset. [Fixed field guide](../../experiments/knowledge.json) · [Procedure and model pins](../../docs/phase6-knowledge-caching.md)

| Model | Method | Cache | Clients | Input hit rate | Median TTFT (ms) | p95 TTFT (ms) | Correct on time/min |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Qwen3 | RAG | cold | 1 | 0.0% | 315 | 323 | 154.1 |
| Qwen3 | RAG | seeded | 1 | 64.5% | 217 | 224 | 245.2 |
| Qwen3 | RAG | seeded | 8 | 64.5% | 714 | 1087 | 444.3 |
| Qwen3 | Stable pack | cold | 1 | 0.0% | 668 | 679 | 80.7 |
| Qwen3 | Stable pack | seeded | 1 | 98.4% | 85 | 88 | 382.3 |
| Qwen3 | Stable pack | seeded | 8 | 98.4% | 186 | 216 | 1406.4 |
| Qwen3.5 | RAG | cold | 1 | 0.0% | 315 | 320 | 155.1 |
| Qwen3.5 | RAG | seeded | 1 | 48.0% | 275 | 283 | 207.0 |
| Qwen3.5 | RAG | seeded | 8 | 48.0% | 904 | 1500 | 321.4 |
| Qwen3.5 | Stable pack | cold | 1 | 0.0% | 649 | 652 | 83.2 |
| Qwen3.5 | Stable pack | seeded | 1 | 87.9% | 129 | 133 | 298.8 |
| Qwen3.5 | Stable pack | seeded | 8 | 87.9% | 457 | 684 | 611.1 |

![Seeded first-token latency and quality-adjusted goodput across one, four and eight clients on Qwen3 and Qwen3.5](seeded-qa.png)

Markers on the lines show medians across three repeats. Small dots show individual repeats. At eight clients, stable packs delivered 1,406 correct, on-time answers/min on Qwen3 and 611 on Qwen3.5. Seeded RAG delivered 444 and 321 respectively. Per-repeat priming took 2.14 s for the twelve Qwen3 document seeds and 2.02 s for the three Qwen3 pack seeds. On Qwen3.5 the corresponding times were 2.15 and 1.95 s. [All group measurements, including four clients](qa-groups.csv)

| Model | Method | Exact answers | Token F1 | Evidence recall | Evidence precision | Within both limits | Highest qualifying client count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Qwen3 | RAG | 324/324 | 1.000 | 100.0% | 75.0% | 324 | 8 |
| Qwen3 | Stable pack | 324/324 | 1.000 | 100.0% | 37.5% | 324 | 8 |
| Qwen3.5 | RAG | 324/324 | 1.000 | 100.0% | 75.0% | 324 | 8 |
| Qwen3.5 | Stable pack | 324/324 | 1.000 | 100.0% | 37.5% | 324 | 8 |

The latency and goodput cells are medians of the three repeat statistics. Within each repeat, p95 uses linear interpolation across 27 requests. Hit rate is the share of input tokens reported as cached. The quality table pools all cold and seeded group requests, including repetitions of the same 27 questions. Exact match preserves answer order and ignores case and punctuation. Token F1 gives partial credit for overlap. Evidence precision and recall use only the 24 answerable questions. Each RAG pair includes every labeled supporting document, while a pack also supplies all other entries in its district. The full-attention prompts contained 1,976–1,992 input tokens for RAG and 3,893–3,911 for packs. Hybrid prompts contained 1,992–2,007 and 3,921–3,938 respectively. The largest tested load was eight simultaneous clients, matching the eight configured engine slots. This supplies a lower bound for these short-answer questions. Peak hardware throughput and capacity at higher offered loads remain unmeasured. [Request-level answers and deadlines](qa-requests.csv)

## Independent document restoration

The single-stream Transformers control and both restore variants used the same Qwen3 model, greedy decoding, prompt tokens and document order. The trial covered 12 questions with two retrieval orders and three repeats. The cache stored each document independently in pinned CPU memory. The restore path copied tensors to the L4, rotated the keys to the new absolute position and attached the tensors to the current context. The tail variant recomputed the last quarter of each document in context. Restore timing includes host transfer, key rotation and attachment. It excludes the subsequent tail forward pass. The controls use Transformers SDPA, so their latency comparisons apply within this table.

| Method | Ranked order exact | Reverse order exact | Same output IDs as full forward | Median TTFT (ms) | Median restore (ms) | Median transferred (MiB) |
| --- | --- | --- | --- | --- | --- | --- |
| Full forward | 36/36 | 36/36 | 72/72 | 406 | 0.0 | 0.0 |
| Restore whole documents | 21/36 | 18/36 | 39/72 | 127 | 29.0 | 270.4 |
| Restore 75%, recompute tails | 21/36 | 15/36 | 36/72 | 290 | 34.2 | 202.7 |

Building the twelve-document host bank took 3.81 s and stored 1.58 GiB of logical K/V tensors. Whole-document restoration reduced median TTFT from 406 to 127 ms. For the Alder–Birch question, the full forward returned `ochre indigo`. Whole-document reuse returned `ochre ochre` in ranked order and `indigo ochre` in reverse order. Recomputing the last quarter of each document still left the earlier tokens encoded without their new preceding context. The quality result applies to these two relocation methods on this field guide. [Answers, token IDs and byte counts](document-restore.csv)

## Hybrid state, storage and authorization scope

| Model | Input tokens | Attention K+V (MiB) | Convolution (MiB) | Recurrent (MiB) | Total (MiB) |
| --- | --- | --- | --- | --- | --- |
| Qwen3 | 256 | 36.00 | 0.00 | 0.00 | 36.00 |
| Qwen3 | 1024 | 144.00 | 0.00 | 0.00 | 144.00 |
| Qwen3 | 2048 | 288.00 | 0.00 | 0.00 | 288.00 |
| Qwen3.5 | 256 | 8.00 | 1.50 | 48.00 | 57.50 |
| Qwen3.5 | 1024 | 32.00 | 1.50 | 48.00 | 81.50 |
| Qwen3.5 | 2048 | 64.00 | 1.50 | 48.00 | 113.50 |

These are measured Transformers tensor payloads for one sequence. Qwen3 used 144 KiB of BF16 attention KV per input token. Qwen3.5 used 32 KiB per token across eight full-attention layers, plus 49.5 MiB of convolution and recurrent state across 24 linear-attention layers. vLLM selected 576-token attention blocks for Qwen3.5 and reported 9.92% padding of recurrent pages. Its startup profile reported 10.96 GiB available for Qwen3 KV (76,800 token slots) and 10.47 GiB for Qwen3.5 (255,350). Its corresponding memory-based concurrency estimates at the entire 18,432-token context were 4.17 and 13.85. These estimates describe memory capacity under the engine's accounting. The eight-client figures above are measured. [Tensor sizes](state-bytes.csv)

The scope probe uses an identical wetland prompt accessible to both scopes. It records first access, repeated access within the same scope and first access in a different scope. Data selection also enforces the district access decision before retrieval. Cache namespaces cover model and tokenizer revisions, adapter identity, corpus version and digest, scope and prompt format. The experiment uses synthetic scopes. The cached-token sequences were **0, 3840, 0** for Qwen3 and **0, 3456, 0** for Qwen3.5.

## Phase 5 controls

| Phase 5 first offer | Input / output tokens | Cached tokens | Phase 5 TTFT (s) | Replay TTFT (s) | Phase 5 total (s) | Replay total (s) |
| --- | --- | --- | --- | --- | --- | --- |
| background | 16,384 / 1,024 | 12,288 | 1.62 | 1.23 | 50.94 | 45.65 |
| offline | 8,192 / 2,048 | 0 | 1.76 | 1.51 | 100.45 | 81.34 |
| interactive | 8,192 / 500 | 6,144 | 0.63 | 0.46 | 19.85 | 19.69 |

The replay reconstructed the first arrival from each unbounded Phase 5 repeat and seeded the same four prefixes. All three prompt hashes and cached-token counts matched. Phase 5 timed requests through an SSM tunnel and continued submitting arrivals during long decodes. Phase 6 used host loopback and let each control finish in isolation. The end-to-end differences include those conditions. The QA workload uses fixed concurrency, much shorter outputs and an exact-answer requirement. Phase 5's 2.82 on-time requests/min and 40.2 useful output tokens/s under cache-aware admission describe the historical four-class open-loop trace. [Paired replay measurements](phase5-replay.csv) · [Phase 5 overload results](../2026-12-10-l4-overload/report.md)

## Reproduction and resource lifetime

The completed run used vLLM 0.35.0, PyTorch 2.14.0+cu132, CUDA 13.2, Transformers 5.25.1, BF16 eager inference, eight engine slots, a 2,048-token chunk budget and an 18,432-token maximum context. Both models ran sequentially on the same NVIDIA L4. The trial retained 163 checksum-listed files in the private archive. An independent download matched the manifest, and the reducer verified all 48 native groups, 216 document trials and three Phase 5 replays. An initial container launch required the image's `python3` executable. A subsequent run completed the Qwen3 arm and both tensor-size probes but exposed an obsolete hybrid CLI flag. The final full matrix used vLLM 0.35’s native hybrid prefix caching. The 216 document-trial output sequences were identical in both runs that completed this arm. Earlier attempts remain archived separately. [Benchmark procedure](../../docs/phase6-knowledge-caching.md)

On December 10, 2026, EC2 launched one Oregon g6.2xlarge at 12:25:22 pm Pacific and recorded the termination transition at 1:05:39 pm, 40 min 17 s later. EC2 confirmed termination, root-volume deletion and cutoff-schedule removal by 1:12:29 pm Pacific. At the AWS Oregon Linux on-demand price of $0.9776/h, the launch-to-transition interval represents **$0.66** of compute. Using the later cleanup verification time gives a conservative upper estimate of **$0.77**. EBS, public IPv4 and retained S3 storage are additional charges.
