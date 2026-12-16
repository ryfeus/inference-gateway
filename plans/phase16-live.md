# Phase 16 · Live engine contracts

Use only the approved Phase 15 pair, its original timers and private archives. No new infrastructure, public API, persisted customer data or gateway behavior. Run vLLM on the trial L4 and SGLang on the peer. Compare paths **within** each engine. Use the Phase 14 weights, tokenizer and single-user template. Set the batch width to one. Restrict this experiment to one synthetic owner and a local engine. This cannot establish multi-tenant isolation.

## Boundary

Keep the [CPU token grammar](phase16-engine-contract.md) as a separate profile. The live profile carries the same versioned token input, trusted scope, tier, deadline and greedy sampler plus a finite set of **exact output strings**. Two segmentations can spell the same string. Explicitly reject an exact token-path constraint on this profile. Bind escaped alternatives to the engine regex at dispatch. Reject unsupported models, options, roles, sampling and scopes before generation. No tool execution. Do not turn off a constraint after a failure.

- Chat uses the engine template and the same finite constraint as the token arm. Token dispatch includes frontend tokenization, serialization, validation, the engine adapter and returned text handling. A token-only control omits the constraint. Measure compact request and internal bytes separately.
- Examine visible stream chunks, finish, usage, token IDs where exposed, first differing output position, prompt digest and cache reuse. Validate the pinned template independently. Distinguish token counts from direct ID evidence. Count visible first and second events separately from token gaps when the API buffers output. A failed or incomplete response is never goodput. Abort on malformed streams, duplicate terminal usage or unsupported configuration. Archive failures, never replay individual offers.
- Flush KV at each arm boundary. Before scoring, issue each unique grammar twice with a flush before each request to distinguish first use from reuse. Test a conflicting instruction with and without constraints. Disconnect a long stream after first content on both paths and check recovery with a fresh request. Keep these checks outside the timed groups.

## Paired score

Use indices 0, 4, 8, 12, 16, 18, 20, 22 from each half of the 48 Phase 11 offers. Request a code, a compact JSON action and a compact tool call from each. Keep the original 500/1,000 ms budgets. Add four Phase 14 streams capped at 24 tokens as a separate transport check. Three rotated arm orders, same inputs and release order within each repeat. No concurrent traffic. Measure the full serial drain per group. Count a decision only if the complete exact form maps to an acceptable answer and finishes by deadline. Report the full offer denominator, goodput, p95 first content, p95 completion, gaps and individual repeats. Report fixed streams separately.

Keep the [original gates](phase16-engine-contract.md#live-follow-up) for the constrained comparison on each engine. Require zero drift, unauthorized reuse, invalid constrained answers or dropped options plus at least 95% of chat's on-time correct decisions/s and at most 110% of chat's p95 first-content latency. Use pooled decision results for these ratios. Missing evidence blocks adoption. Report label and text agreement independently. A locally valid answer can be wrong.
