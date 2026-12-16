# Phase 2B measurement guide

[Experiment contract](../plans/phase2b-cache-pressure.md) · [Pinned workload](../experiments/cache-pressure.json) · [Historical control](../results/2026-12-09-l4-prefix-cache/report.md)

## Running and restoring

After provisioning one approved worker with the [lab procedure](live.md), run `make live-phase2b`. The source archive contains the two pinned image references, the model revision, scripts and inputs. A single GPU lock covers all arms. The worker runs one server at a time, copies checkpoints to private storage between arms and waits for the GPU sampler to close before hashing. The default arm order is BF16, FP8, cache off, local snapshot probes, then the three earlier engine controls.

To resume collection after a connection interruption, use `python3 scripts/run_live.py --resume .lab/<run>`. For a failed individual arm on the same worker, set `LAB_PHASE2B_ARM` to `bf16`, `fp8`, `off`, `tiers`, `old-off`, `old-native` or `lmcache` before running the live target. This creates a separate invocation with its own archive. Keep the original failed invocation. Check matching source, model and settings before combining any results. Stop the worker promptly with `scripts/lab teardown` after confirming the evidence. The cutoff runs from initial provisioning.

Reduce the complete restored output directory locally. The reducer checks paired identities, actual output token IDs, counter deltas and storage records. The optional tracking path creates a local MLflow database with a run per pressure phase and mode.

```bash
uv run --frozen python benchmarks/pressure_report.py .lab/<run>/out .lab/phase2b-tables
uv run --frozen --extra trial python benchmarks/pressure_figures.py \
  .lab/phase2b-tables --tracking .lab/phase2b-tracking
```

The December 11 trial used two invocations. The first recorded an output permission failure for the earlier engine’s cache-off control. To reproduce that report from the two verified archives, pass `--retry old-off .lab/<retry>/out` to the reducer together with the initial output directory. This option requires an explicit failure record for that arm, a successful retry, and matching model configuration, tokenizer hash and earlier runtime versions. Use the [archived source commits](../results/2026-12-11-l4-cache-pressure/provenance.json) to check the workload too.

## Reading the evidence

Each pressure request contains a fixed record and access letter, repeated filler, and a 32-token question suffix. The answer is one greedy token. Each set is swept three times in numerical order. Key zero is requested again after every four set accesses. A new one-use record enters after each eight. The curves show the offered set sizes and include both types of additional traffic. The last four-record segment tests recovery. No reset occurs between sweeps. All three arms use the same configured byte budget, request order and 2,048-token scheduler budget. FP8 concerns KV storage only. The server receives the default FP8 scaling policy without a separate calibration dataset.

The hit percentage divides GPU hits by offered shared-prefix tokens. The suffix is excluded from that denominator. A repeat miss means a previously seen key received zero cached tokens. The block lifetime histogram counts recycling of both full and partial blocks. The reducer subtracts one recycled tail per serial request and checks the full-block balance for each pass. This calculation assumes 64-token blocks, an aligned 1,024-token prefix, a 32-token suffix, one output token and a 256-token warm-up prefix. It does not generalize to concurrent traces. The runner sets the [KV metric sampling probability](https://docs.vllm.ai/en/stable/configuration/engine_args/) to one. A single miss can require many blocks. A first use can evict older blocks even if no repeat miss follows. Active request preemption comes from a separate counter. The scheduler log counts context and decode tokens per iteration. Subtract computed prefill and generated tokens after the first token of each request to obtain excess work. All pressure offers remain in the denominator. Goodput divides correct first tokens arriving within 150 ms by elapsed request-group time, excluding metric collection.

The earlier engine uses the Phase 2 comparison image with an 8 GB LMCache L1 tier and 256-token chunks. A cold construction is followed by a GPU-resident query and a new suffix after GPU-only reset. The cache-off control always recomputes. The comparison checks hits and computed tokens separately at each step. The direct Transformers probe uses the same lengths plus 64 and 128 tokens, with different timing boundaries. It measures synchronized execution from device input IDs to a first-token prediction. A CPU snapshot is packed once and held in pinned memory. Local disk reads require instance-store backing and aligned Linux direct I/O. The disk path includes checksum verification, staging and host-to-device copy. The restart probe launches a fresh container, loads the same model and reads the first snapshot at each length. The runner never uploads the KV tensor files. They disappear with the worker.

The four original mismatch groups are selected using [stored input and output digests](../experiments/phase2-output-hashes.json). Each contains four fixed suffixes, with 32 greedy output tokens per request. Synthetic random token sequences have no semantic labels. A separate repeated 4K experiment holds suffix 2 fixed and varies the other requests, including explicit space-token padding of shortened companions. Submitting four concurrent calls does not guarantee that all four run in the same engine iteration. Compare the observed batch sizes and full-pass controls before attributing differences to the cache or engine build.
