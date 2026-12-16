# Phase 9B · Candidate reuse with CLM-8B on one L4

Caching CLM’s action vectors cut median second-decision latency from **208 to 77 ms** on structured context. Including the initial catalog encode, correct on-time throughput rose from **2.51 to 3.71 decisions/s**. Both treatments answered **24/48 correctly and on time (50%)**. On the same inputs in Phase 9A, fresh Decider delivered **42/48 at 15.81/s**. CLM showed measurable reuse, while the specialized and generative baselines retained the quality and throughput lead on this fixture. [CLM treatment measurements](policies.csv) · [Phase 9A results](../2026-12-11-l4-generative-decisions/report.md)

![Correct on-time throughput and attainment across three matched context policies](candidate-reuse.png)

## Agent decisions

| Context | Action cache | Correct | Correct on time / offered | Correct on time/s | First / second p50 (ms) | p95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Full history | Off | 18 | 10/48 (20.8%) | 0.24 | 813 / 885 | 1240 |
| Full history | On | 18 | 12/48 (25.0%) | 0.31 | 815 / 771 | 1211 |
| Structured | Off | 24 | 24/48 (50.0%) | 2.51 | 207 / 208 | 211 |
| Structured | On | 24 | 24/48 (50.0%) | 3.71 | 207 / 77 | 209 |
| Latest update | Off | 24 | 24/48 (50.0%) | 2.46 | 208 / 207 | 212 |
| Latest update | On | 24 | 24/48 (50.0%) | 3.58 | 208 / 76 | 213 |

In each cached treatment, the 24 sessions encoded four actions on the first offer and reused all four on the correction. This saved 96 of 192 candidate encodes. The first and second states were always encoded independently. Full-history state encoding averaged 740 ms per offer, so saving the action pass alone left most decisions outside their accuracy or latency targets. With latest-update summaries, every correct CLM choice was on time. Only 10/24 corrections were correct, compared with 14/24 initial choices. All 144 cached held-out choices matched their fresh counterparts. The maximum candidate-probability difference was 0.00000132. [Per-offer decisions and scores](decisions.csv) · [Per-repeat counts](repeats.csv)

With latest-update context, CLM had mean confidence 0.723 and accuracy 0.500. Its candidate-normalized multiclass Brier score was 0.790 and ten-bin expected calibration error was 0.330. It answered 2/8 retrieval-routing offers correctly and 6/8 completion offers correctly. The strongest Phase 9A result on this context was Qwen3.5 at 48/48 correct on time and 18.24/s. At the measured replay rates and $0.9776 per instance-hour, the timed compute per 1,000 correct on-time decisions was about $0.076 for cached CLM with latest-update context and $0.015 for that Qwen3.5 baseline. [Family outcomes](families.csv) · [CLM elapsed time and calibration](policies.csv) · [Phase 9A measurements](../2026-12-11-l4-generative-decisions/policies.csv)

## Candidate catalog cost

The table shows median times over three repeats for 21–24-token states, batching up to 32 action embeddings per HTTP call. Cold and edit columns measure action encoding and projection. The warm column includes the fresh state encoding, lookup and scoring end to end. Each projection used 2,048 bytes, or 512 FP32 values. The experiment reserved 1 MiB for the action pool. [All catalog measurements](catalogs.csv)

| Actions | Cold action encode (ms) | Cold vectors | Warm decision (ms) | One-action edit encode (ms) |
| ---: | ---: | ---: | ---: | ---: |
| 2 | 74 | 4 KiB | 74 | 67 |
| 8 | 148 | 16 KiB | 74 | 67 |
| 32 | 184 | 64 KiB | 74 | 68 |
| 64 | 369 | 128 KiB | 75 | 67 |

For 64 candidates, the repeated short-state decision took **444 ms fresh and 75 ms cached**. With 2,070–2,073 state tokens, it took **1,013 ms fresh and 637 ms cached**. Reordering the short-state catalog reused all vectors and took 74 ms. Editing one description encoded one new vector and brought the complete short-state request to 141 ms. The old text remained resident. Replacing all 64 descriptions required 64 new encodes and took 540 ms. After cold, repeat, reorder, edit and replacement, 129 distinct vectors occupied 258 KiB of the reserved pool. These byte counts exclude host dictionary and object overhead. [Catalog stages](catalogs.csv)

Encoding 64 short-state candidates individually took 4.16 s for the cold action pass, compared with 369 ms when batched up to 32. The warm lookup and assembly of 64 vectors took 0.10 ms. A populated catalog benefits later offers with identical or mostly unchanged descriptions, even when the state changes. A long fresh state still incurs a substantial encoder pass. For stable state with new questions, Phase 8 measured the complementary benefit of a resident Decider state. For two evolving full-history offers, Phase 9A’s Qwen3 prefix cache reached 34/48 correct on time at 2.79/s, and Decider’s registered immutable state with an updated question reached 36/48 at 3.21/s. [Catalog controls](catalogs.csv) · [Phase 8 state timings](../2026-12-10-l4-state-reuse/report.md) · [Phase 9A on the same agent cases](../2026-12-11-l4-generative-decisions/report.md)

## Choice stability

Across the catalog controls, **131/135** cached choices matched fresh scoring. Two changes followed a one-description edit and two occurred with entirely new descriptions. The edits changed two correct fresh answers to incorrect answers. The other two changes switched between incorrect choices. The fresh winner’s margin in all four cases was at most 0.0171. The largest candidate-probability difference across all catalog pairs was 0.01934. The two changes on all-novel catalogs occurred with zero action hits, so a stale cached action cannot explain those cases. The run did not isolate a particular numerical kernel. [Per-request probabilities, cache activity and labels](catalog-requests.csv)

## Workload and timing

The replay used the six development sessions as a live smoke test, then ran twelve held-out two-step sessions twice. Each treatment saw the same 48 offered decisions as Phase 9A. The routing target was 500 ms and the workflow target was 1,000 ms. Goodput divides correct decisions finished on time by summed session seconds. Attainment divides the same count by all offers. The timer covers context construction, local calls to the pooling API, head projection, candidate lookup and choice construction. It includes populating an initially empty catalog on the first offer. Model startup and allocating an empty 1 MiB arena are outside the timer. Phase 9A was a separate run on the same instance type. CLM used the native engine in-process with a loopback encoder request. The Phase 9A clients used loopback decision or completion endpoints. [Phase 9A measurements](../2026-12-11-l4-generative-decisions/report.md) · [Benchmark contract](../../plans/phase9b-candidate-reuse.md)

The pinned CLM implementation joins the visible state and question, embeds each candidate description independently, and projects the pooled embeddings through separate learned heads. The state encoder ran on every offer. The only reusable objects in this trial were normalized FP32 action projections held on the CPU. The heads ran with one CPU thread. The raw embedding cache and vLLM prefix cache were disabled in both treatments. The GPU encoder used BF16 and last-token pooling. Every agent input, candidate order and label was checked against the fixture. All held-out payload digests matched the archived Phase 9A reference. An independent replay with the pinned tokenizer reproduced the encoder’s token counts for all 630 development, held-out and catalog requests. Full-history states with their question used 270–3,893 tokens. Structured states used 53–104 and latest-update states used 53–85. [Pinned model card](https://huggingface.co/Contrastive-LM/CLM-v0.1-8B/tree/e939398d4556fcd9400c76fa8c5a513202f42b0a) · [Native scorer](https://github.com/Contrastive-LM/CLM/blob/458fa3dcace4ea8b065289d03d4df12452ddd7aa/src/clm/engine.py)

## Scope

The held-out corpus contains 24 unique decisions. Repeating the same offers measures run-to-run variation. All corrections supersede previous evidence, which favors latest-update selection. The constructed catalog controls use a clearly stated operation and domain and serve a different purpose from the agent quality comparison. The latency measurements cover one dependency-paced client. Saturated throughput, multiple clients, and production catalog popularity remain open. [Fixture](../../experiments/agent-decisions-v1.json) · [Known limitations](../../knowledge/known-limitations.json)

## Run record

One Oregon g6.2xlarge ran the BF16 backbone with last-token pooling, an 8,192-token limit and at most 32 sequences. The L4 had 23034 MiB and sampled peak device usage was 20,666 MiB. The upstream model and code revisions, checkpoint hash, image digest, software versions and measured memory are recorded in the provenance.

Time from launch to the EC2 termination request was 19 min 44 s, approximately $0.32 at the Oregon on-demand rate. Counting the entire 26 min 25 s through verified teardown gives $0.43. Both estimates exclude EBS, IPv4 and retained storage. AWS confirmed instance termination, root-volume deletion and cutoff removal. The ten files listed in the raw manifest and the staged runtime source were independently restored and SHA-256 checked. The six CSV tables reproduced byte for byte. Six MLflow runs retain the primary treatment metrics. [Archive and lifecycle](provenance.json) · [Replay commands](../../docs/replay.md#phase-9b-candidate-reuse)
