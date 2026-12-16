# Phase 8.5 · Decision context engineering

Compare six context builders on the same constructed agent traces. Test whether compact context retains decisive evidence, and whether moving current observations across the native attention boundary preserves the correct action when a request changes. Preserve Phase 7 ticket generation and replay one single-question, eight-choice historical anchor at each of 1K, 4K, 8K and 16K. Require exact payload hashes, report choice agreement and maximum per-candidate drift against the earlier full pass (diagnostic threshold 0.02).

## Workload and controls

Use version 1 of a constructed corpus with skill, tool, retrieval, escalation, completion and next-action decisions. Each session has two ordered observations with different correct actions. Hold out entire sessions. Keep four candidate IDs and their order fixed across policies, both versions and engines. Serialize event IDs and bodies in chronological order. The full and immutable policies expose the same stable header, history and observations. The immutable policy moves the observation suffix into native choice instructions. Compare both layouts on fresh passes and on the Phase 8 GPU registry. The pinned native renderer enforces the combined context limit. The state attends bidirectionally within the state. Question tokens attend bidirectionally across the whole state and their own question.

Recent history fits whole events into a 256-token state budget. Lexical retrieval ranks events by task terms with recency tie-breaking. Structured state uses matching work-item metadata. A deterministic extractive summary keeps the latest matching update. Builders must have no access to labels or evidence annotations during selection. Include archival noise, unrelated activity, and changed observations. Measure retained decisive event IDs, context construction, token counts, candidate vectors, margins, latency, registration bytes and cold/warm costs. Trace IDs, relative arrivals, state versions and predecessor IDs support Phase 9C replay.

## Acceptance and measurement

Run a development smoke before two held-out repeats. Use the same serial session order across treatments in a repeat. Measure two sequential decisions, offering the second after the first finishes. Count all offers, including errors. Include construction and registration on demand in client latency. Sum measured session wall times for correct on-time decisions per elapsed second and divide the same count by all offers for attainment. Report per-family outcomes, changed-observation accuracy, matched vectors, evidence loss, and errors. Use 500 ms for routing and 1,000 ms for workflow checks, fixed before evaluation as experimental objectives. Flag a margin at or below 0.02 as a near tie. The immutable policy qualifies for further trials only with zero additional errors on corrections relative to fresh full history, no net accuracy loss, and improved cold-inclusive goodput. This small paired screen cannot establish population noninferiority.

For the first Phase 9A baseline, run the historical sixteen Qwen3 controls with individual constrained questions, prefix cache off and on. Reset the enabled cache before each session and retain actual per-request hit counts. Apply the same control to the new full-history fixture. Use the Phase 7 rendering, tokenizer checks and candidate-normalized output. Restart the engine to change cache mode and count the cold first question. Qwen3.5 and broader Phase 9A comparisons follow this anchor.

## Operation and reproducibility

Use one Oregon g6.2xlarge sequentially, with the existing four-hour cutoff and encrypted 220 GiB root volume. Budget 45–90 minutes, with a four-hour compute estimate of $3.91 at the December 9 lab rate. Allow roughly $0.10 for gp3 and $0.02 for IPv4 over four hours, plus retained private archive storage (under $0.03/month for 1 GiB at the lab planning rate). Verify actual launch, archive checksums, instance termination, root-volume deletion and cutoff removal. Preserve raw records and model/source pins. Ordinary checks use local fixtures. No change to serving authorization, persistence or protocols.


## Sequential arm handoff

The launcher must hold the single-GPU lock through the foreground trial. Background samplers and archive mirror children must release their inherited lock descriptors when that trial ends. A busy lock must produce a distinguishable archived failure. Exercise serialization, post-exit reacquisition and archive collection on the live host.
