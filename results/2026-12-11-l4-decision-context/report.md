# Decision context and prefix reuse on one L4

Decider’s latest-update summary delivered **46/48 correct decisions on time (95.8%) and 17.11 correct on-time decisions/s**. Fresh full history delivered 30/48 (62.5%) and 1.58/s. Registering an immutable state and moving updates into the question delivered 36/48 (75.0%) and 3.24/s, including registration. The summary result applies to traces where the newest observation supersedes the previous request.

## Held-out offers

| Model and treatment | Correct | Correct on time / offered | Attainment | Correct on time/s | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| Decider · fresh full history | 40 | 30/48 | 62.5% | 1.58 | 403 | 616 |
| Decider · register each full history | 40 | 30/48 | 62.5% | 1.47 | 432 | 638 |
| Decider · fresh stable state + dynamic question | 42 | 30/48 | 62.5% | 1.60 | 399 | 610 |
| Decider · registered stable state + dynamic question | 42 | 36/48 | 75.0% | 3.24 | 127 | 617 |
| Decider · recent history | 26 | 26/48 | 54.2% | 8.93 | 61 | 63 |
| Decider · lexical retrieval | 38 | 38/48 | 79.2% | 13.98 | 56 | 58 |
| Decider · structured state | 42 | 42/48 | 87.5% | 15.63 | 56 | 57 |
| Decider · latest-update summary | 46 | 46/48 | 95.8% | 17.11 | 56 | 57 |
| Qwen3 · full history, prefix cache off | 40 | 32/48 | 66.7% | 1.45 | 470 | 677 |
| Qwen3 · full history, prefix cache on | 40 | 34/48 | 70.8% | 2.72 | 156 | 664 |

Each treatment received the same 48 offers, consisting of 24 unique decisions repeated twice. All completed. Rejections, cancellations and timeouts were zero. The denominator for goodput is the sum of the 24 measured two-offer session durations. These are serial, dependency-paced measurements. [Policy totals and calibration](policies.csv) · [Repeat-level results](repeats.csv)

![Correct decisions on time per second and per offer](context-policies.png)

## Qwen3 single-question prefix caching

The historical replay used 16 exact Phase 7 states and 160 single-question prompts. With caching off, Qwen3 answered 129/160 correctly in 331.71 s and matched 160/160 earlier single-question choices. With caching on, it answered 129/160 correctly in 44.05 s, a 7.53× speedup for the complete serial control. Native usage reported 1,253,376 cached tokens out of 1,408,264 prompt tokens with caching on. Every session started with zero hits. The previously measured joint-output accuracy was 38/160 and the earlier uncached single-question accuracy was 129/160. [New controls](qwen-controls.csv) · [Phase 7 representation control](../2026-12-10-l4-decisions/representation.csv)

| State | Questions per state | Correct off | Correct on | Seconds off | Seconds on | Speedup |
|---|---:|---:|---:|---:|---:|---:|
| 1K | 4 | 13/16 | 13/16 | 3.13 | 1.60 | 1.96× |
| 1K | 16 | 59/64 | 59/64 | 11.31 | 3.63 | 3.11× |
| 16K | 4 | 11/16 | 11/16 | 62.38 | 16.98 | 3.67× |
| 16K | 16 | 46/64 | 46/64 | 254.90 | 21.84 | 11.67× |

At 1K, the median first cache-enabled request took 174 ms across eight states. The median of their subsequent per-state median latencies was 49 ms. At 16K these figures were 3,952 ms and 100 ms. In all 16 sessions the cumulative cache-on request time stayed below cache-off by the second offer at the latest. First-offer differences occurred with zero hits. They include process and timing variation. Both cache modes matched every historical single-question choice. [Cold costs and cumulative crossover by session](qwen-controls.csv)

The new full-history sessions produced 40/48 correct choices with caching off and 40/48 with it on. Caching preserved all 48 matched choices. The largest absolute candidate-normalized probability change was 0.00049 (rounded up). On the second offers the engine reused 59,904 prefix tokens across 24 requests, with a median end-to-end latency of 80 ms. The first offers took a median 438 ms and received zero hits. The same single-token code constraints, candidate order, model revision and prompt bytes applied in both modes. Qwen3 used fresh processes for its off and on arms. Model startup and between-session cache resets were outside the timed windows. Compact Qwen prompts, Qwen3.5 hybrid state and higher concurrency remain for Phase 9A. [Request-level cache counts and latency](paired.csv)

## What changed across the attention boundary

Fresh full history and fresh immutable-layout prompts exposed byte-for-byte identical evidence in the same order when joined across the state/question boundary. Moving the observations into the question raised accuracy from 40/48 to 42/48. GPU registration of that immutable state preserved the fresh-layout choice on all 48 offers. The largest candidate probability change versus identical-input fresh execution was 0.0200. Registering the entire changing history also preserved all 48 fresh choices, with a maximum change of 0.0187. The smallest held-out Decider margin was 0.0415, above the predeclared 0.02 near-tie threshold. The Phase 7 single-question historical probes reproduced all four probability vectors exactly, including the two wrong high-context decisions. [Paired outcomes](paired.csv) · [Historical controls](anchors.csv)

With immutable state, the first offer paid a median registration cost of 327 ms across 24 sessions. It used a median 41.0 MiB of frozen GPU storage. Median end-to-end latency was 386 ms for the initial decision and 77 ms for its correction. Fresh full-history medians were 375 and 416 ms. Registering the evolving full history paid for 48 encodes and delivered 1.47 correct on-time decisions/s. Reusing an immutable handle paid for 24 encodes, delivered 3.24/s and raised attainment from 62.5% to 75.0%. The predeclared gate passed with zero additional errors on corrections, two more correct decisions overall and higher cold-inclusive goodput. [Gate](immutable-gate.csv) · [Stage times and bytes](paired.csv)

## Where context selection lost evidence

Summary construction averaged 0.011 ms per offer. Enforcing the recent-history token budget by tokenizing candidate windows averaged 3.85 ms. The multiclass Brier score was 0.039 for the summary and 0.299 for fresh full history. [Construction and calibration measurements](policies.csv)

The latest-update summary kept the decisive event on 48/48 offers and answered all 24 corrected offers correctly. Its only mistake occurred on the initial escalation forecast, repeated twice. It sent reconciliation of conflicting sales forecasts to basic lookup. Both the structured and summary builders had all decisive evidence. Structured history also kept superseded requests, and the two retrieval sessions accounted for the four additional errors relative to the summary.

The 256-token recent window dropped the decisive event on 24/48 offers. It answered four of those 24 correctly. On the next-action release trace, lexical retrieval omitted both the retry instruction and its later replacement across the paired versions. Decider selected release in all four offers across repeats. The lexical builder retained decisive evidence on 44/48 offers. [Error taxonomy and retained evidence](paired.csv)

## Decision-family guidance

Each family contains four unique held-out decisions evaluated twice. Counts below are correct choices out of eight, before applying latency targets. The guidance applies to the next matched replay.

| Family | Fresh full | Structured | Latest update | Guidance for the next replay |
|---|---:|---:|---:|---|
| Skill selection | 8 | 8 | 8 | Pass the current request and the skill catalog. The compact treatments met every deadline. |
| Tool selection | 8 | 8 | 8 | Use the current work item and the ordered tool catalog. Preserve tool changes in the new request. |
| Retrieval routing | 4 | 4 | 8 | Prefer the newest matching information need when it explicitly supersedes an earlier request. |
| Escalation | 4 | 6 | 6 | Keep the explicit escalation policy and test more conflicting-source cases. Both compact variants missed the same initial request. |
| Completion | 8 | 8 | 8 | Pass the latest verification result, including receipt withdrawals. |
| Next action | 8 | 8 | 8 | Select by work-item metadata. Lexical retrieval lost the decisive event in one of the two traces. |

[Per-family accuracy, latency and goodput](families.csv)

## Scope of the measurement

Six development sessions preceded twelve held-out sessions. Each synthetic session supplied one initial observation and one superseding observation, four fixed ordered candidates, and an explicit correct action for each version. Each treatment processed 24 unique held-out decisions twice. Candidate positions and session order were matched, and each repeat used the same causal arrival rule. The benchmark included context construction, the loopback request, registration when needed and handle cleanup in session wall time. The configured limits were 500 ms for routing and 1,000 ms for workflow checks. These are experimental targets. The samples contain no concurrent load or decisions requiring several independent pieces of evidence across time.

The summary is an extractive rule that selects the latest update tagged to the work item. Raw state counts exclude the choice instructions and candidate catalog. On held-out offers, summary states contained 50–57 raw tokens and fresh full histories contained 1,228–3,868. Decider uses a bidirectional state. A question can attend to all state and question tokens, while the state cannot attend to the question. The pinned native renderer accepted all 216 case-policy combinations at 140–3,983 combined tokens against the 32,768-token limit. Fresh Decider references expose overall service and queue times. Registered requests also expose encode, question and readout times. Qwen latency includes the round trip and constrained decoding. [Fixture](../../experiments/agent-decisions-v1.json) · [Predeclared contract](../../plans/phase8.5-context-contract.md)

## Verification and cost

One Oregon `g6.2xlarge` ran Decider and the two pinned Qwen3 processes sequentially. EC2 confirmed termination, the encrypted 220 GiB root volume was deleted, and the independent cutoff was removed. Launch to final verification took 35 minutes 59 seconds. The Oregon on-demand compute rate was $0.9776/hour. Estimated EC2 cost was $0.48 through the shutdown request, or $0.59 counting the full verification window. Both estimates exclude EBS, IPv4 and retained S3 objects. During the measured sessions, estimated compute per 1,000 correct on-time decisions was $0.016 for the latest-update summary, $0.084 for registered immutable state and $0.172 for fresh full history. These session estimates exclude setup and teardown.

The first Qwen launch exited before model execution. An isolated Linux probe reproduced the prior launcher's inherited GPU lock on a detached child. The corrected launcher holds the lock in its foreground parent. A second probe verified exclusion of a concurrent claimant and immediate acquisition after the foreground command returned. Both Qwen arms then completed on the original worker.

All three successful raw archives, the failed launch record and their source snapshots were independently restored from private S3 and checksum-verified. Ten finished local MLflow runs record the policy metrics. The local CI entry point, `make verify`, passed 36 tests, the package build, Terraform formatting and Terraform validation. Hosted CodeBuild was not triggered for this working-tree run. [Archive digests and teardown evidence](provenance.json) · [Replay commands](../../docs/replay.md#phase-85-decision-context-replay)
