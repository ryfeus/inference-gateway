# Typed decision inference on one L4

Strands Decider answered **58 of 60** short agent decisions correctly. Qwen3-4B with constrained output answered **47 of 60**. On the longer ticket-routing workload, Decider's within-request state reuse made it efficient to ask multiple questions, but its accuracy fell sharply as the synthetic state grew. Across the matrix, Qwen returned decisions slightly faster and Decider returned more correct decisions per second. A matched Qwen control showed how strongly the result depends on output format. Separate calls raised accuracy from 38/160 to 129/160, at 7.9× the elapsed time. [Labeled cases](labels.csv) · [Full load matrix](grid.csv)

## Matched load matrix

Both engines completed all 1,856 requests in their 256 load combinations. The four levels on each axis were 1K/4K/8K/16K raw state tokens, 1/4/8/16 questions, 2/8/32/64 candidates and 1/4/8/16 simultaneous clients. Each arm answered 13,456 questions. Every matched request had the same state, ordered questions, candidate meanings and gold labels. Decider chose 9,171 correct answers (68.2%), and joint-output Qwen chose 3,718 (27.6%). Across the summed wave durations, that was **3.11 versus 3.39 completed decisions/s**, or **2.12 versus 0.94 correct decisions/s**. A larger question bundle contributes more decisions to these pooled rates.

| Raw state tokens | Decider accuracy | Joint Qwen accuracy | Decider decisions/s | Joint Qwen decisions/s |
|---:|---:|---:|---:|---:|
| 1,024 | 99.0% | 30.1% | 15.88 | 13.20 |
| 4,096 | 94.6% | 29.8% | 6.68 | 6.25 |
| 8,192 | 58.6% | 28.2% | 3.14 | 3.38 |
| 16,384 | 20.3% | 22.4% | 1.32 | 1.54 |

Each state-length row pools 64 load combinations and 3,364 decisions per engine. Each heatmap cell pools 841 decisions across the question and client counts. States contain sixteen work tickets, with repeated neutral text between the first eight and the last eight. The benchmark tests the interaction between long padding, finding the right ticket and choosing its route. Natural long documents or agent histories may behave differently. [Generator and answer keys](../../benchmarks/decision_cases.py)

![Accuracy for Decider and Qwen by state length and number of candidates](routing-accuracy.png)

## One joint Qwen response or one call per question

Qwen's matrix accuracy averaged 60.8% for one question and 22.8% for sixteen. To test whether jointly emitting a string of answer codes contributed to this gap, we replayed sixteen original states at one client. Each state received both representations with matching text and candidate order. The experiment alternated which representation ran first. The split calls ran sequentially and reprocessed the state each time, with prefix caching disabled.

| Raw state tokens | Questions per state | Joint correct | Split correct | Joint time per state | Split time per state |
|---:|---:|---:|---:|---:|---:|
| 1,024 | 4 | 9/16 | 13/16 | 0.33 s | 0.72 s |
| 1,024 | 16 | 11/64 | 59/64 | 0.93 s | 2.88 s |
| 16,384 | 4 | 5/16 | 11/16 | 4.11 s | 15.58 s |
| 16,384 | 16 | 13/64 | 46/64 | 5.00 s | 63.05 s |

Times are medians across four distinct states per row. Across all sixteen states, separate calls answered **129/160 correctly in 328.9 seconds**, versus **38/160 in 41.5 seconds** jointly. On those exact inputs, native Decider answered all 80 short-state questions and 13/80 long-state questions correctly. Split Qwen answered 72/80 and 57/80 respectively. On this subset, splitting improved Qwen's long-state choices at a substantial latency cost. Giving each question its own prompt changes both the visible evidence from other questions and the output sequence, so this control measures their combined effect. [Matched control](representation.csv)

The joint replay agreed with the original four-client Qwen run on 148/160 choices (38 correct on replay, 37 originally). Both used greedy constrained decoding. Client count and server process differed between the two measurements. [Representation procedure](../../docs/phase7-decisions.md#matched-qwen-output-format-control)

## Latency, concurrency and device memory

At one client with four questions and eight candidates, Decider completed the 1K request in 199 ms and Qwen in 322 ms. At 16K, the same shape took 4.95 s and 4.13 s respectively. Each point in the left panel is one matrix observation. The right panel shows the median and range across three repeated waves at 1K. [Repeated waves](anchors.csv)

![Four-question request latency by state size, and decisions per second by client count](decision-serving.png)

| Simultaneous clients | Decider decisions/s | Joint Qwen decisions/s | Decider p95 latency | Joint Qwen p95 latency |
|---:|---:|---:|---:|---:|
| 1 | 20.40 | 12.92 | 196 ms | 309 ms |
| 4 | 20.09 | 16.57 | 767 ms | 960 ms |
| 8 | 20.20 | 18.08 | 1,515 ms | 1,769 ms |
| 16 | 20.13 | 18.61 | 3,029 ms | 3,412 ms |

Each row is the median of three repeat statistics. Decider's single backend slot kept throughput near 20 decisions/s while the request queue grew. Qwen's 16-slot scheduler raised throughput with concurrency. In the largest matrix cell (16K state, 16 questions, 64 candidates, 16 clients), p95 latency was 118.4 s for Decider and 127.3 s for Qwen. Those percentiles come from one wave of sixteen observations.

Peak device memory sampled once per second was **13,136 MiB for Decider** and **19,146 MiB for Qwen** on a 23,034 MiB NVIDIA L4. Qwen reserved its KV pool at startup with 85% GPU memory utilization configured. The counts include the process and its allocated pools. The isolated Decider profiles below measure tensor storage and allocator peaks separately. [Device samples summary](memory.csv)

## Accuracy and calibration on agent decisions

Each family contains twelve synthetic, four-way, single-question decisions. Both engines saw the same cases and options. Each case contributes once. Top-label confidence is the probability assigned to the chosen candidate. ECE is the ten-bin, count-weighted gap between confidence and accuracy. Lower ECE and Brier scores indicate closer agreement with the labels.

| Correct out of 12 | Skill selection | Tool selection | Retrieval routing | Model escalation | Task completion | Total |
|---|---:|---:|---:|---:|---:|---:|
| Decider | 12 | 12 | 12 | 10 | 12 | **58/60** |
| Constrained Qwen | 8 | 12 | 11 | 4 | 12 | **47/60** |

| Engine | Accuracy | Mean chosen probability | ECE | Multiclass Brier |
|---|---:|---:|---:|---:|
| Decider | 96.7% | 95.1% | 0.051 | 0.043 |
| Constrained Qwen | 78.3% | 98.4% | 0.200 | 0.404 |

Escalation accounted for both Decider misses and eight of Qwen's thirteen misses. When the destination was missing and could not be inferred, Decider chose clarification. Qwen chose the basic tier with a candidate-normalized probability above 0.999. These probabilities are conditional on the supplied candidates. The sixty examples cover five explicit task definitions and provide no estimate of real-world escalation prevalence. [Per-case choices and probabilities](labels.csv) · [Calibration by family](quality.csv)

## Earlier baselines

The Phase 1 meeting request reproduced the native choices and their probabilities for both the calendar tool (0.9999) and the create action (0.9994). Direct Decider medians were 53.60 ms for one question and 98.96 ms for two, compared with 55.04 ms and 102.59 ms in Phase 1. On the same Phase 7 controls, constrained Qwen took 43.89 ms and 78.01 ms. Each Phase 7 median covers eight warmed requests. [Control measurements](controls.csv) · [Phase 1 paired benchmark](../2026-12-09-l4/report.md#gateway-and-typed-decisions)

Phase 6 supplies the same Qwen3-4B revision on the same instance type. Its 85 ms seeded-pack result measured time to the first generated token on a fixed field-guide QA workload. Phase 7 measures complete typed responses with prefix caching disabled and includes every candidate probability in the response. [Phase 6 evidence](../2026-12-10-l4-knowledge/report.md)

## What Decider computes

A single question runs as one fused backbone pass. Multiple questions share a bidirectional state encoding, then run in separate question rows over its frozen keys and values. Each row attends to the state and its own candidate text. The CPU readout projects the last valid hidden row onto 255 learned codes and normalizes over the legal candidates. The native server admits one backend request at a time, while the backend batches several questions within that request. [Source walkthrough and pinned implementation](../../docs/phase7-decisions.md#native-stage-boundaries)

These synchronized, isolated probes each used 16 questions and eight candidates. Total time includes rendering, data transfer and orchestration. Speedup is the time for 16 full reference passes divided by total time with reuse.

| Raw state tokens | State pass | Question passes | CPU readout | Total with reuse | Question batches | Reuse speedup |
|---:|---:|---:|---:|---:|---:|---:|
| 1,024 | 113 ms | 281 ms | 2.5 ms | 0.40 s | 1 | 5.6× |
| 4,096 | 609 ms | 509 ms | 2.6 ms | 1.13 s | 2 | 9.2× |
| 8,192 | 1,719 ms | 618 ms | 2.6 ms | 2.35 s | 3 | 12.1× |
| 16,384 | 4,693 ms | 878 ms | 2.6 ms | 5.60 s | 6 | 13.8× |

At 16K the full reference took 77.1 seconds. The state cache held exactly **18 KiB per rendered state token**, spread across 15 writing layers. The native framing added 13 tokens to each raw state, giving 288.2 MiB of cached tensor storage at 16K. The 16 CPU readout rows occupied 96 KiB. The 16K reuse probe reached 11.14 GiB of PyTorch-allocated GPU memory, including model weights. Phase 6 measured 144 KiB per token for full-attention Qwen3 KV under that model's cache layout. [Stage measurements](profile.csv) · [Phase 6 state sizes](../2026-12-10-l4-knowledge/state-bytes.csv)

Across twelve reuse-versus-full comparisons, **110 of 112 top choices matched**. Both changes occurred at 16K with 16 questions. One switched between candidates with reported probabilities 0.1861 and 0.1818 under reuse. The other tied at 0.1783 at the API's four-decimal precision. The largest absolute candidate-probability change across the 112 questions was 0.0146. Phase 8 can use the full pass as an oracle and track probability drift and near-tie label changes separately. [Paired reuse checks](reuse.csv)

## Reproduction and evidence

The experiment used one Oregon g6.2xlarge on December 10, 2026. Decider ran Strands Decider 0.4.0, Transformers 5.27.0 and PyTorch 2.15.0. Qwen ran vLLM 0.35.0 in eager BF16 with chunked prefill, disabled prefix caching and a 76,800-token GPU KV pool. The engines occupied the GPU sequentially. Input construction and warm-ups preceded the timed requests. The primary grid has one synchronized wave per cell. The short concurrency controls have three repeats, and the Phase 1 meeting controls have eight. This experiment covers native serving, with the gateway outside the timing path. [Procedure](../../docs/phase7-decisions.md) · [Workload configuration](../../experiments/decisions.json)

Independent restores from the private artifact store verified all **539 primary files** and **23 representation-control files** against their SHA-256 manifests. The exported tables include every load combination, task family and reference profile. Raw archives include the per-question candidate probabilities, request identities, device samples and engine logs. Two finished MLflow runs retain the model revisions, settings, quality metrics, evidence tables and figures. [Source and archive digests](provenance.json)

AWS confirmed the instance terminated, the encrypted root volume was deleted and the cutoff schedule was removed at 4:30 PM Pacific. From launch through verification was 2 h 59 min. Pricing that entire interval at the Oregon on-demand Linux compute rate of $0.9776/hour gives a conservative compute estimate of $2.92. Storage and artifact charges are separate.
