# Phase 6 knowledge caching

Use the Phase 5 L4, pinned Qwen3-4B, BF16 eager execution, FCFS, eight engine slots and 2,048-token chunk budget as the native serving baseline. Apply the interactive first-token and completion limits to the QA workload. Report Phase 5's four-class open-loop goodput separately from QA throughput.

Freeze a synthetic field guide and an answer key. Run dynamic lexical retrieval and deterministic domain packs on the same questions, including questions with multiple supporting documents and unanswerable questions. Retain ordered evidence IDs, stream usage, exact answers and timing. Score normalized exact match, token F1, evidence recall and precision. Gate useful QA completions on exact match and both latency objectives. Sweep offered concurrency up to the engine limit and distinguish the largest tested level from saturation.

Run the native workloads on Qwen3 and Qwen3.5. Include model and tokenizer revisions, adapter identity, corpus digest, authorization scope and prompt format in each cache namespace. Exercise cross-scope misses with identical text and invalidate on compatibility changes. Keep private serving ports on loopback.

For independent-document reuse on Qwen3, compare a fresh joint forward pass with restored document KV under changed order and preceding context. Preserve absolute rotary positions, measure transferred bytes and synchronized restore time, and compare generated answers with the matched full forward. Separate the instrumented single-stream measurements from vLLM serving throughput.

Measure warm and cold behavior, exclude priming and engine initialization from timed throughput, and preserve their costs separately. A failed stream or interrupted group cannot certify a completed run. Allow EC2 to select an Oregon default subnet when a pinned zone lacks capacity. Keep the original cutoff across placement retries. Store raw evidence, model configurations and checksums, validate the restored archive, then release the GPU resources within the approved four-hour window.
