# Phase 3 prefill interference contract

Measure token delivery to incumbent decode streams while long, uncached prompts enter the same scheduler. Use the Phase 1 GPU, model, image and sampler, and the Phase 2 token-ID workload and raw counter evidence.

## Invariants

Use a dedicated, loopback-only engine under the lab lock. Hold request bodies, prefix-cache state, context length, sampler, GPU memory target and arrival policy constant across the main budget sweep. Include a chunking-disabled reference at a valid full-prompt budget and a chunking-enabled run at that same budget. Check the effective scheduler settings on the live engine.

## Measurement and failure behavior

Release the burst only after every incumbent has streamed a minimum number of tokens. Record all token events, request starts, the release marker and final usage on one monotonic clock. Run matched incumbent-only controls with the same bodies and release rule. Measure the gap crossing the release boundary and the gap that spans the last burst first-token arrival. Preserve raw events including coalesced deliveries. Record failed, shortened, or non-overlapping streams and exclude invalid comparisons. Retain partial runs and artifacts for diagnosis.

## Verification

Local tests exercise window boundaries, the release barrier and failed streams. Live acceptance requires exact counts and no prefix hits, three matched repetitions per main budget, incoming TTFT, incumbent token gaps and worst stalls, and a TTFT-versus-TBT curve. Record known baseline differences and release the authorized host within four hours.
