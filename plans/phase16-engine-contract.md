# Phase 16 · A common generation contract

The INV517 session *Inside the engine that powers Bedrock inference at scale* describes translating public requests at the frontend. Model input, output constraints and sampling instructions travel together. The frontend also assigns a service tier. The same contract lets a router estimate prefix reuse before handing work to either engine.

## Hypothesis and scope

A single frontend can preserve the exact input seen by a pinned model across two API shapes. Token IDs alone cannot distinguish different legal outputs. Test both claims on CPU with existing fixtures and archived runs. No new GPU hours, external calls, production routes or changes to the Phase 11 gateway. Preserve the separate typed decision, registration and deletion interfaces. A generated label does not implement a calibrated probability vector or a state lease.

## Boundary

- Accept a deliberately narrow single-user chat or its already rendered completion equivalent. Resolve a trusted model revision, tokenizer digest and versioned text template. Apply the template exactly once. Reject unknown options, model drift and unsupported content. Never translate arbitrary client token IDs across models.
- The versioned generation input carries prompt IDs, a finite grammar for the constrained cases, an output limit, temperature and EOS policy. Trusted scheduling metadata includes tier and deadline budget. Restrict possible prefix reuse by owner scope, model, tokenizer and template. Output constraints and sampling can change independently of prompt KV. Keep native cache sharing disabled at the shared gateway.
- Use a finite set of canonical token sequences as the grammar for the CPU experiment. Constrain every step, including the end of the output. Fail closed if an adapter cannot honor a feature. No tool execution. Keep native streaming transport separate from a logical sequence of token deltas with positions and terminal accounting. Reject missing, duplicate, reordered and post-terminal deltas.
- Keep all raw documents, IDs and private archives local. Publish digests and counts. No result replay creates a new completion. Cancellation, overload, backend failures and precise stop semantics need live tests before replacing the current path.

## Checks fixed before the CPU replay

1. Regenerate the 48 [Phase 11](../docs/phase11-gateway.md) chat requests, match their recorded request hashes and compare their translated IDs with the independent decision-prompt builder. Include a control that drops the chat template. Require every valid pair to agree.
2. Reconstruct the 12 short streams used by [Phase 10](../docs/phase10-sglang.md) and [Phase 14](../docs/phase14-disaggregation.md). Check every available quiet and mixed-burst variant against the archived input digests, prompt lengths, output counts and token order. Compare output hashes separately. Different schedules can change greedy tokens.
3. For each decision construct choice, strict JSON and strict tool-call examples. Require every allowed path to finish, every tested illegal next token to be excluded, and no silently weakened constraint in any adapter. These are finite languages and synthetic sampler checks. No model-quality claim.
4. Report actual payload sizes separately from transport or latency claims. Count compact UTF-8 JSON bytes and the raw cost of four bytes per input ID. Exclude networking and protocol framing. Do not assume tokenization automatically saves bandwidth.

## Live follow-up

Obtain a separate paid-run approval before testing live. Hold model weights, tokenizer, template, engine build, prompts, batch order, cache state and decoding settings fixed within each engine. Alternate the existing chat API and a token adapter on matched inputs, then repeat with the other engine. Use a token-only negative control for grammar tests. Unsupported features must return explicit errors before sampling.

Compare input IDs, valid tool names and arguments, exact answers, streamed deltas, stop reasons, usage, disconnect behavior and first differing position. Test cold grammar compilation separately from warm reuse. Charge frontend tokenization and detokenization. Measure first token, gap to token two, completion p95, prefix hits, bytes and correct on-time responses per offer and per second. Test Phase 15 routing separately from translation. Require no unauthorized prefix reuse, prompt drift, invalid constrained output or silently lost option. Require at least 95% of baseline useful throughput and at most 10% additional p95 first-token latency in the paired live comparison before considering adoption.
