# Standardizing the generation contract

**Keep the public APIs and translate them once at the frontend.** The router can then compare exact token prefixes and estimate remaining work before choosing an engine. Carry the grammar and sampling parameters with those tokens. An engine that receives only prompt IDs cannot tell whether the response must be one letter, a JSON object or a strict tool call.

This is an **offline CPU replay** of existing Qwen3-4B-Instruct-2507 evidence plus synthetic grammar tests. It implements the idea in the INV517 session *Inside the engine that powers Bedrock inference at scale*, particularly the slide *Tokens in, tokens out… almost*. No GPU was provisioned. The [Phase 11 gateway](../../docs/phase11-gateway.md) continues to forward the original native payloads.

[Experiment design](../../plans/phase16-engine-contract.md) · [Prototype](../../benchmarks/engine_contract.py) · [Replay](../../benchmarks/contract_replay.py) · [Request measurements](requests.csv) · [Constraint checks](constraints.csv) · [References](references.json) · [Provenance](provenance.json)

## What crosses the boundary

| Component | Responsibility |
|---|---|
| Frontend | Accept chat or already rendered completion text. Resolve the trusted model, apply its template once, tokenize and translate requested output restrictions. |
| Dispatch | Carry a trusted scope, service tier and remaining budget. Compare compatible prefix IDs to estimate placement cost. The prototype computes a scoped key only. It enables no shared cache. |
| Generation request | Pin the model revision, tokenizer digest and template version. Carry prompt IDs, output limit, temperature, EOS policy and an optional grammar. |
| Engine adapter | Convert that request into the engine's supported input form. Reject unsupported features before generation. Constrain the sampler at every step for structured output. |
| Response | Return ordered token deltas and terminal usage. A production frontend would also need finish reasons, error and cancellation handling, detokenization and API-specific framing. |

In this design a new public generation format needs one frontend translation. A new engine needs one backend adapter. Both need conformance tests. Native Decider probabilities, state registration and deletion retain separate typed interfaces.

## What the replay established

**Input equivalence.** All 48 regenerated chat requests matched the request hashes in the restored [Phase 11 archive](../2026-12-11-l4-unified-gateway/provenance.json). Each translated to the same token IDs as its independently rendered completion prompt. Omitting the template changed all 48. This comparison checks reconstruction and translation. The Phase 11 logs supply request hashes. Engine-side prompt IDs were unavailable for that phase.

**Archived engine inputs.** Twelve 112-token prompts reproduced the recorded prompt IDs by digest for all 72 streams across [SGLang](../2026-12-11-l4-sglang/report.md) and [vLLM](../2026-12-12-l4-disaggregation/report.md). For each prompt we used the quiet and burst recordings for SGLang separate scheduling, SGLang mixed scheduling and the two-replica vLLM control. The replay consumed 18,432 output tokens, checked monotonic timestamps and reconciled usage. The archive stores ordered batches, so replay constructs offsets. Synthetic tests reject gaps, duplicates and post-terminal events.

**Output agreement is a separate question.** Compare each SGLang record with its corresponding two-replica vLLM record. Positions start at one.

| SGLang schedule | Paired streams | Token one matched | All 256 matched | Median first differing token among mismatches |
|---|---:|---:|---:|---:|
| Separate | 24 | 24 | 2 | 32 |
| Mixed | 24 | 24 | 1 | 26 |
| Combined | 48 | 48 | 3 | 32 |

These historical runs differ in engine, attention implementation, batch formation and host placement. The experiment cannot attribute a difference to the new contract or score the quality of those long responses. The vLLM reference appears once in each schedule comparison.

## Why the grammar belongs with the request

For each of the 48 decision prompts, hold the input fixed and supply three different sets of permitted outputs. The CPU prototype encodes each finite set as exact, prefix-free token sequences. At each step it permits only tokens that extend a still-valid path. A terminal path cannot be extended.

| Output requirement | Example | Complete legal paths accepted | Illegal next tokens rejected |
|---|---|---:|---:|
| Choice | `A` | 192 | 192 |
| Strict JSON | `{"action":"read"}` | 192 | 1,048 |
| Strict tool call | `{"name":"choose_action","arguments":{"action":"read"}}` | 192 | 2,392 |
| Total | | 576 | 3,632 |

Each example illustrates the shape. The replay uses the four actual candidates for each fixture. It tries one deliberately invalid alternative per step along each legal path. This tests mask mechanics on a finite language. It does not sample a model, validate arbitrary JSON Schema, judge a tool choice or execute a tool. The local vLLM builder maps one-token choices to an allowlist. Both prototype engine adapters reject multi-step grammars until a live binding is implemented. This is a limit of these adapters.

## Transport and placement

Across the 60 unconstrained inputs, compact JSON for the dispatch contract occupied 251,513 bytes versus 255,236 for the original chat requests. The long decision requests shrank by 2.2% in aggregate. Short stream inputs grew by 18.9%. These figures include dispatch metadata on the contract side. Four bytes per prompt ID alone would take 198,696 bytes, excluding metadata. No network or latency improvement follows from this size comparison.

The [remaining-work experiment](../../plans/phase15-routing.md) could consume the same token IDs for matching prefixes and estimating uncached work. For the next live test, vary only the contract with routing fixed, then vary routing with the contract fixed. Measure constrained answer validity, token two, completion latency and useful output through drain. The [live design](../../plans/phase16-engine-contract.md#live-follow-up) lists the acceptance checks and required approval.

## CPU reproduction

Use Python 3.12 and set `TOKENIZER` to a local `tokenizer.json` with the digest in [provenance](provenance.json). The replay rejects a different digest. A matching tokenizer was already cached locally under the pinned Qwen3-0.6B snapshot. Its file matched both 4B archives byte for byte by SHA-256. Only the tokenizer file was reused. The single-user template was checked independently against the recorded 4B inputs.

```bash
uv run --frozen --extra trial python benchmarks/contract_replay.py .lab/phase16/replay "$TOKENIZER"
```

The portable path checks the public digest references and recomputes the request and grammar tables. To verify the original event batches, append `--archives "$PHASE10_OUT" "$PHASE11_GATEWAY" "$PHASE11_CLOSED" "$PHASE14_TRIAL_OUT"`. Use the [closed Phase 11 manifest](../2026-12-11-l4-unified-gateway/report.md) for the final gateway log. The original and portable replays produced identical files. No weights or provider calls are needed.
