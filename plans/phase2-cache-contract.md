# Phase 2 prefix cache comparison

## User-visible behavior

Run a single-GPU Qwen benchmark against the published Phase 1 L4 baseline. Replay short and long Phase 1 controls, then compare identical long prompts with caching disabled, with native vLLM caching, and with an LMCache host-memory tier. Store request traces, engine configuration, cache counters and timings alongside the report.

## Invariants and boundaries

Keep the Phase 1 command and settings reproducible. Hold the model revision, engine version, GPU, dtype, sampler and request bodies constant within the long-context comparison. Use unique shared prefixes for independent repetitions and distinct suffixes for measured requests. Limit lab endpoints to the host. Run one engine at a time under the existing GPU lock.

## State and protocol

Record exact token counts from the completions protocol and measure streaming time to first token. Prime each prefix, measure GPU-resident reuse, then reset only the engine's GPU prefix index while retaining host cache state. Keep reset latency outside request timing. Attribute host restores only with external-hit evidence. Report absent measurements as unavailable.

## Failure and concurrency

Record cold, resident and post-reset conditions independently. Preserve partial traces and logs if a mode fails. Concurrent requests in a resident batch share a prefix. A single request after reset isolates the restore from reuse by siblings. Stop and remove run-owned services on exit.

## Authorization and verification

Verify workload identity, accounting, cache attribution and comparison logic offline. Live acceptance requires successful streams, exact input/output lengths, matched cold controls and cache-tier counter evidence on the GPU. Provisioning a new paid host requires explicit approval under the plan.

## Scope of this trial

This first comparison uses BF16 and a CPU tier. Natural eviction under pressure, the preemption boundary, FP8, NVMe and remote persistence require separate trials.
