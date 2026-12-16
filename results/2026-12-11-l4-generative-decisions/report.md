# Phase 9A · Generative decision baselines on one L4

On the latest-update summaries, Qwen3.5 completed **48/48 decisions correctly and on time (100%), at 18.24/s**. Qwen3 had the highest measured rate, **20.02/s at 46/48 (95.8%)**. Fresh Decider delivered **17.24/s at 46/48 (95.8%)**. Neither Qwen engine recorded any prefix hits on these summaries. The larger context treatments show where native reuse mattered. [All 20 treatments](policies.csv)

![Correct on-time decisions per second and per offer across the three matched contexts](matched-decisions.png)

## Matched agent decisions

| Context | Model and reuse | Correct | Correct on time / offered | Correct on time/s | p95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: |
| Full history | Decider, fresh | 40 | 30/48 (62.5%) | 1.56 | 627 |
| Full history | Qwen3, cache off | 40 | 32/48 (66.7%) | 1.47 | 670 |
| Full history | Qwen3, cache on | 40 | 34/48 (70.8%) | 2.79 | 646 |
| Full history | Qwen3.5, cache off | 30 | 24/48 (50.0%) | 1.13 | 643 |
| Full history | Qwen3.5, cache on | 30 | 24/48 (50.0%) | 1.88 | 650 |
| Structured | Decider, fresh | 42 | 42/48 (87.5%) | 15.81 | 57 |
| Structured | Qwen3, cache off | 36 | 36/48 (75.0%) | 15.22 | 51 |
| Structured | Qwen3, cache on | 36 | 36/48 (75.0%) | 16.19 | 50 |
| Structured | Qwen3.5, cache off | 36 | 36/48 (75.0%) | 13.50 | 57 |
| Structured | Qwen3.5, cache on | 36 | 36/48 (75.0%) | 13.58 | 58 |
| Latest update | Decider, fresh | 46 | 46/48 (95.8%) | 17.24 | 57 |
| Latest update | Qwen3, cache off | 46 | 46/48 (95.8%) | 19.87 | 51 |
| Latest update | Qwen3, cache on | 46 | 46/48 (95.8%) | 20.02 | 51 |
| Latest update | Qwen3.5, cache off | 48 | 48/48 (100.0%) | 18.14 | 57 |
| Latest update | Qwen3.5, cache on | 48 | 48/48 (100.0%) | 18.24 | 56 |

Both repeats produced the same on-time counts for all three latest-update configurations. Decider and Qwen3 each missed the same initial escalation decision in both repeats. With structured evidence, Decider answered 42/48 correctly and on time, ahead of both generative models at 36/48. On full history, Qwen3 with caching led the three matched models at 34/48. Decider with an immutable registered state and changing evidence in the question delivered 36/48 at 3.21/s including registration. Re-registering the evolving full history delivered 30/48 at 1.45/s. [Per-decision outcomes](decisions.csv) · [By family](families.csv) · [By repeat](repeats.csv)

Qwen3.5, Qwen3 and Decider had latest-update multiclass Brier scores of 0.015, 0.074 and 0.039, respectively. These describe the probabilities normalized over the offered actions on 24 unique decisions. At the Oregon on-demand rate, the measured timed intervals correspond to $0.0149, $0.0136 and $0.0158 of compute per 1,000 correct on-time decisions respectively, assuming continuous replay at those rates. Provisioning, model startup and idle time are counted separately in the run’s total cost. [Scores and elapsed seconds](policies.csv) · [Cost basis](provenance.json)

## Where the prefix cache helped

On full history, every second offer reused prefix tokens. Qwen3 reused a median of 2,496 and reduced median second-offer latency from 467 to 81 ms. Qwen3.5 reused 2,304 and reduced it from 460 to 103 ms. Its total elapsed time fell while attainment stayed at 24/48. With structured prompts Qwen3 reused 64 tokens at the median. Qwen3.5 recorded zero hits on every structured prompt. Its engine reported a 576-token attention block for hybrid state. Neither engine recorded a hit on any latest-update offer. The small on/off timing differences for those prompts cannot be attributed to prefix reuse. [Native counters, token lengths and latencies](decisions.csv)

All 144 paired agent choices per generative model were unchanged by caching. Probability vectors nevertheless moved. The largest Qwen3 change was 0.1792 for the structured correction in the transfer escalation case, which both cache settings answered incorrectly. Qwen3.5’s largest agent difference was 0.0304. [Per-offer choice and probability drift](decisions.csv)

## Historical ticket replay

| Representation and model | Correct / 160 | Total elapsed (s) |
| --- | ---: | ---: |
| Qwen3 joint, archived Phase 7 control | 38 | 41.51 |
| Qwen3 single, cache off / on | 129 / 129 | 325.12 / 43.18 |
| Qwen3.5 single, cache off / on | 153 / 153 | 246.42 / 41.07 |
| Decider fresh single / joint | 94 / 93 | 395.72 / 44.35 |

Separate questions raised Qwen3 accuracy from 38 to 129 correct. Caching retained all 160 of its single-question choices and made their elapsed time close to the historical joint run. Qwen3.5’s total stayed at 153 correct when caching was enabled, but two choices changed. One 1K ticket became incorrect and one 16K ticket became correct. The maximum candidate-probability changes for ticket cache on/off were 0.0871 for Qwen3 and 0.0753 for Qwen3.5. [Ticket runs](tickets.csv) · [Individual choice changes](ticket-pairs.csv)

By the second question, cached cumulative time was below uncached time for every ticket lane in both models and stayed below through each tested sequence. All first requests had zero hit tokens, including the lanes where a small first-request timing difference put cache-on ahead at question one. At 16K, enabling caching reduced the median of the eight lanes’ subsequent-request medians from 3,856 to 99 ms for Qwen3 and from 2,871 to 109 ms for Qwen3.5. The corresponding cold first requests took about 3.86 and 2.92 s with caching enabled. [Cold, warm and sustained crossover by lane](prefix-crossover.csv)

## Decider registration and batching

On the 16K states with sixteen independently submitted queries, median time per lane was 77.21 s for fresh singles, 5.65 s for a fresh joint request, 1.16 s for serial queries against a resident state and 1.32 s for a same-state burst against a resident state. Charging registration brought the latter two to 5.83 and 5.99 s. A cold joint request was faster when all sixteen questions were available together. Registration paid off when the same state was already in use or the alternative was re-encoding it for each arrival. [Ticket timings](tickets.csv)

Across all eight lanes of each state length, median registration was 121 ms at 1K and 4.62 s at 16K. Charging one registration plus each serial query’s client time, the cumulative total fell below fresh singles by question two in all eight 1K lanes and by question one in all eight 16K lanes. This crossover is relative to fresh singles. The cold registered totals reconstruct registration and service intervals measured separately on the same worker. [Registration crossover](registration-crossover.csv)

Against fresh singles on 160 questions, native joint changed three choices, registered serial changed three, same-state bursts changed two and mixed-state bursts changed three. The largest absolute per-candidate differences were 0.0092, 0.0080, 0.0083 and 0.0092, respectively. All four native same-lane modes answered every 1K question correctly. Fresh singles answered 14/80 correctly at 16K. Reuse preserved the long-context quality limitation on these tickets. [Native choices and vector differences](ticket-pairs.csv)

Every mixed wave dispatched four distinct states together. At 16K and sixteen questions per state, the 64 mixed requests used sixteen dispatches and 3.95 s of hot service. Charging the four serial registrations raised that total to 22.62 s. These waves submit four requests at once. The agent sessions submit one dependent request at a time. [Observed dispatch composition and registration costs](tickets.csv)

## What was timed

Each treatment replayed the same 12 held-out two-step sessions twice. The client offered the correction after receiving the first answer. Routing decisions had a 500 ms target and workflow decisions had a 1,000 ms target. Session timing included prompt construction, response processing and any registry cleanup. The first offer paid for any registration or prefill. Model startup and the per-session prefix reset took place outside the timer. Goodput divides correct, on-time decisions by summed session seconds. Attainment divides the same count by all 48 offers. This measures one dependency-paced client. The repeated decisions share inputs and gold labels. [Fixture](../../experiments/agent-decisions-v1.json) · [Contract](../../plans/phase9a-decision-baseline.md)

The historical control used sixteen exact Phase 7 ticket states, four lanes for each combination of 1K or 16K state tokens and four or sixteen questions. State lengths use the Decider tokenizer. The Qwen arms received identical prompt bytes, candidate codes and order, with per-model token counts recorded separately. Every single-question generative response contained one greedy constrained token. Probability comparisons use the offered candidates in the same model and representation. [Paired ticket decisions](ticket-pairs.csv) · [Prompt-cache counters](prefix-crossover.csv)

All five arms ran sequentially on one NVIDIA L4 with 23,034 MiB. Both Qwen engines ran vLLM 0.35.0, BF16 eager execution, a 32,768-token model limit, a 2,048-token prefill budget and at most 16 sequences. Qwen3.5 used language-model-only mode. Sampled peak GPU memory was 15,440 MiB for Decider, 19,118 MiB for cached Qwen3 and 18,934 MiB for cached Qwen3.5. The raw archives retain the model and tokenizer versions, native usage counters and per-question receipts. [Pins, memory samples and checksums](provenance.json)

## Scope of the comparison

Each constructed correction supersedes the preceding update. Extracting the latest relevant update is unusually favorable on this fixture. Phase 8.5 already evaluated these same held-out sessions. The repeated paired comparison supports a choice among these treatments for this workload. A corpus with independent historical constraints, unseen traces and overlapping arrivals is needed to estimate production accuracy and capacity. [Phase 8.5 report](../2026-12-11-l4-decision-context/report.md)

Phase 9B can use these three context policies and their measured baselines to compare cached candidate encodings with state and prefix reuse. The existing labels and replay are also suitable for a matched CPU ranker control. [Phase 9B scope](../../plans/phase9b-candidate-reuse.md)

## Run record

The Oregon g6.2xlarge ran for 48 min 53 s from launch to the EC2 termination request. At $0.9776 per instance-hour this gives an estimated $0.80 of compute, or $0.91 using the full 55 min 44 s through verified teardown. These estimates exclude EBS, IPv4 and retained storage. AWS confirmed instance termination, root-volume deletion and cutoff removal. All 726 files listed in the five raw manifests and all five runtime source snapshots were independently restored and SHA-256 verified. Re-running the reducer reproduced all eight CSVs byte for byte. Twenty local MLflow runs retain the treatment metrics. [Archive digests and lifecycle](provenance.json) · [Replay and analysis commands](../../docs/replay.md#phase-9a-generative-decision-replay)
