# Keep the grammar when moving tokenization to the frontend

**The token contract preserved the chat result on both engines. IDs alone lost 45 correct on-time decisions out of 144 on each engine.** Every failed format check was parseable JSON. The mistake was in the action argument. Thirty-six outputs used a letter code where an action name was required and 21 named an action outside the allowed set.

[Main findings](../README.md) · [CPU profile](../2026-12-12-engine-contract/report.md) · [Live criteria](../../plans/phase16-live.md) · [Adapters and replay](../../docs/phase16-engine-contract.md) · [Provenance](provenance.json)

## What changed at the boundary

The INV517 interpretation is to accept public chat requests at the edge and schedule generation using a model-specific representation. In this test the frontend rendered one user turn, tokenized it with the pinned tokenizer and transmitted a versioned request with exact allowed strings, the greedy sampler, output limit and EOS policy. The trusted envelope included scope, tier and deadline. An adapter passed IDs and an escaped finite grammar to vLLM completions or SGLang native generation. The baseline used the engine's chat endpoint with the same grammar. One negative control removed only the constraint from the token path.

The internal message made a local serialization round trip. A separate frontend service, a new network hop and production routing were outside this trial. All paths used the engine's text decoding. The timings include frontend work and receipt of the returned text. We did not measure a separate frontend detokenizer. Only synthetic actions were generated. No tools ran.

## Paired results

Each arm processed the same 16 decision cases in three forms, three times. Deadlines were 500 ms for urgent offers and 1,000 ms for regular offers. Each engine ran alone on an L4. Order rotated, KV was flushed before each arm and grammar first use was measured separately. The table pools all three serial drains for each path, including frontend processing. The first response is the first nonempty text event.

| Engine and path | Exact form / 144 | Correct | Correct on time | Correct on time/s | p95 first, ms | p95 complete, ms |
|---|---:|---:|---:|---:|---:|---:|
| vLLM chat | 144 | 120 | 108 | 2.403 | 296.7 | 551.2 |
| vLLM tokens + grammar | 144 | 120 | 108 | 2.403 | 298.4 | 550.2 |
| vLLM tokens alone | 87 | 72 | 63 | 1.405 | 297.5 | 578.8 |
| SGLang chat | 144 | 120 | 108 | 2.420 | 305.1 | 541.9 |
| SGLang tokens + grammar | 144 | 120 | 108 | 2.422 | 307.3 | 541.3 |
| SGLang tokens alone | 87 | 72 | 63 | 1.416 | 310.8 | 569.7 |

**Both engines passed the performance thresholds** of at least 95% of chat goodput and at most 110% of its first-response p95. Retention was 100.00% and 100.06% respectively, with p95 increases of 0.59% and 0.75%. These small differences give no reason to claim a speedup. Each constrained repeat delivered 36/48. Pooled p95s differ from individual-repeat p95s because the percentile interpolates across a large gap in these small samples. Token-path repeat p95s were 222.5–230.2 ms on vLLM and 230.9–233.1 ms on SGLang. [All repeats and pooled results](summary.csv)

| Output requested | Constrained valid / correct / on time | Token-only valid / correct / on time |
|---|---:|---:|
| One of four codes | 48 / 42 / 42 | 48 / 42 / 42 |
| JSON action | 48 / 39 / 39 | 21 / 15 / 15 |
| Tool name and arguments | 48 / 39 / 27 | 18 / 15 / 6 |

These counts held on each engine. Constrained delivery reached 54/72 for each tier. Token-only delivery fell to 36/72 urgent and 27/72 regular. The tool row shows why a legal response needs two further checks. Nine legal calls chose a wrong action and twelve correct calls arrived late. [Per-offer checks](offers.csv)

## What the checks establish

- **Inputs and streams.** The local template, frontend IDs and both server tokenizers agreed for all 156 inputs per engine, including repeated offers. Prompt usage matched. Both constrained paths reported the same 52,800 cached decision tokens per engine, with matching counts on each offer. Within each engine chat and tokens agreed on all 144 decision strings, stop reasons, output counts and 12 short streams. vLLM exposed matching output IDs. SGLang chat exposed text and usage without output IDs, so exact chat-to-native ID parity is unverified there.
- **Across engines.** The two token paths matched output IDs on all 144 constrained decisions. Only 8/12 free streams matched for all 24 tokens. First differences occurred at positions 9, 23, 16 and 2. The cap and length stop held on both. Matching prompt IDs alone cannot guarantee interchangeable output. [First differences](cross-engine.csv)
- **Second event.** Each short stream returned 24 visible chunks. The p95 gap from first to second was 30.6 ms for chat and 30.8 ms for tokens on vLLM, 26.3 and 26.8 ms on SGLang. The equivalent decision gaps were 35.2 and 35.3 ms, 33.3 and 33.9 ms for the 96 decisions with two visible events per path. A one-letter decision can end with an invisible stop token. The tables distinguish visible chunks from raw ID arrivals.
- **First use.** With KV flushed before each call, median first response across seven grammar pairs went from 52.9 to 51.2 ms on vLLM and 157.9 to 59.8 ms on SGLang. The first vLLM pair alone went from 784.7 to 290.0 ms. These observations include runtime warmup and ordinary prefill. They do not isolate compiler time.
- **Enforcement and cancellation.** Both constrained paths resisted the conflicting instruction. Both bare paths followed it. Closing a 512-token stream after first text and submitting a fresh decision succeeded on all four engine/path combinations. From starting the cancelled stream through the follow-up and cache flush took 225–228 ms. This does not establish the precise moment of GPU reclamation. [Controls](controls.csv)
- **Wire cost.** The compact internal JSON totaled 479,913 bytes per engine across 144 decisions. The chat requests totaled 479,586 bytes for vLLM and 472,818 for SGLang. Engine-bound token requests totaled 455,577 and 440,889 bytes. The internal and engine-bound representations belong to distinct steps. Serialization, tokenization and adapter preparation together took 4.0 and 6.5 ms at p95 on the token path. There is no general bandwidth saving here.

## Decision

Keep the public API and test a common generation boundary behind it. Carry the grammar, versioned input identity and sampling options together. Keep probability vectors, registration and state lifetime on their typed interfaces. This finite text grammar permits any segmentation of the legal string. The offline token-path grammar is stricter. A frontend requiring that profile must reject this adapter.

Limit adoption to the experiment. It tested one trusted synthetic owner, one model, short single-turn requests and serial execution. Multi-tenant isolation, cancellation under load, general schemas, multi-turn templates and exact SGLang chat IDs remain unverified. The shared gateway is unchanged.
