# Phase 2B · Sustained cache pressure and storage tiers

## Scope

Replay the four batches that accounted for the 13 Phase 2 mismatches, with the original seed and suffix IDs. Keep random token streams separate from labeled retrieval prompts. Measure natural turnover, storage costs, and output changes on the same Qwen3-4B-Instruct-2507 revision. No changes to the gateway or its shared-cache trust boundary.

## Controls

- Use pinned vLLM images. Replay the historical batches on the original comparison image. At 4K also repeat the focal request alone and with equal, ragged and padded companions across both engine builds. Retain prompt digests, output token IDs and actual iteration sizes. Record versions, scheduler settings and the narrower context of the pressure trial.
- Run cache-off, BF16 and supported FP8 KV at equal configured bytes on the newer engine. Verify the L4, compute capability, runtime FP8 conversion and installed engine support first. Require the FP8 server to start and complete a labeled request. Use greedy answers. Report label accuracy and token differences separately. If a probe fails, retain the diagnostic and omit unsupported conclusions.
- Drive a continuous serial trace through growing and shrinking prefix sets with a hot item and a stream of one-use items. No resets inside the trace. Collect engine counter deltas for hits, computed prompt tokens, block evictions and request preemptions. Reconcile against engine iteration work. Separate cold compulsory misses from lost reuse. Score correct answers within 150 ms per offer and per elapsed second.
- Compare native GPU hits, full recomputation and LMCache host restoration down to a single 256-token chunk. Use explicit GPU reset only for isolated restore probes. Include construction costs and transport evidence.
- In an independent Transformers experiment, freeze BF16 prefix KV and compare recomputation with matched GPU, pinned CPU and instance-local direct NVMe reads at 64–4,096 tokens. Verify local instance-store backing. Never substitute EBS for local NVMe. Time construction, synchronization, transfers, suffix and first token separately. Validate a versioned local snapshot in a fresh process. This tests process restart on the same machine only.

## Failure and verification

Use a private per-run location and atomic manifest publication for the local tensor cache. Require the checkpoint revision, prompt, schema, dimensions, file size and checksum to match before using restored tensors. Refuse malformed or incomplete observations. Never reuse across models, trust scopes or machines. No storage service or public endpoint is added. The disposable cache lives only on this authorized worker.

Use CPU fixtures for exact inputs, scheduling, counter reconciliation, invalid cache records and comparisons. Validate before deploying. Archive evidence through the existing single-worker live path and confirm source and artifact checksums, instance termination, volume deletion, cutoff removal and local checks. Budget about 40–100 minutes at $0.9776/hour for one Oregon g6.2xlarge plus about $0.02–0.06 for disk and IPv4, with small retained archives charged separately. The independent cutoff remains 239 minutes.
