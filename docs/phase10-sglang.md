# Reproducing the focused SGLang comparison

The [experiment contract](../plans/phase10-sglang.md) selects three controls from the existing vLLM archives. The GPU trial only runs SGLang. The two engines use separate Oregon L4 workers from separate runs. Compare the matched cases within each experiment. Do not pool their throughputs.

## Running the server

The [image pin](../serving/phase10.env) selects the Linux x86-64 manifest of [SGLang 1.0.0](https://github.com/sgl-project/sglang/releases/tag/v1.0.0). The launcher checks the installed release, GPU and BF16 support before downloading the [pinned model](../serving/models.env). The worker runs one server at a time with an exclusive GPU lock. The native `/generate` endpoint receives token IDs, greedy sampling, fixed output length and incremental streaming. Explicit priority zero is meaningful. A successful stream requires terminal metadata, the expected number of output IDs and the end marker. Each run stores the server settings, request timings, output IDs, private metrics and logs. No gateway routes change.

Follow the [live procedure](live.md) under a new GPU authorization. Run `make live-phase10` once on the worker and keep the invocation record in the ignored lab directory. A disconnected collector can resume with `python3 scripts/run_live.py --resume .lab/<run>`. Each completed arm is copied to the private bucket. Verify the final manifest and source snapshot before teardown. The optional `LAB_PHASE10_ARM` selects one of `radix`, `hicache`, `separate`, `mixed`, `lpm` or `priority` on the same worker. The reducer accepts a replacement via `--retry-arm ARM OUT` only for an explicit failure and verifies the build, model and tokenizer.

## Defaults and overrides

The [launcher](../scripts/phase10-trial.sh) fixes the page size at 64 tokens, prefill chunk size and prefill limit at 2,048, and turns off prefill and decode CUDA graphs. It requests incremental token delivery at every step. The [recorded settings](../results/2026-12-11-l4-sglang/provenance.json) show what the running server accepted.

- SGLang 1.0.0 [enables radix caching with LRU eviction](https://github.com/sgl-project/sglang/blob/v1.0.0/python/sglang/srt/arg_groups/fields/memory.py) by default. The pressure control retains this behavior. HiCache adds write-through host storage and uses direct I/O with a page-first layout. Both prefill configurations disable radix caching.
- The [scheduler defaults](https://github.com/sgl-project/sglang/blob/v1.0.0/python/sglang/srt/arg_groups/fields/schedule.py) use FCFS with priority and mixed batches disabled. The separate prefill case keeps those settings. The mixed case and both scheduling cases add `--enable-mixed-chunk`.
- The scheduling comparison switches to `lpm` for prefix matching or enables priority with FCFS. To match the Phase 4 convention, priority serves smaller numbers first and reduces the preemption threshold from 10 to 0. The [four classes](../experiments/scheduling.json) use −10, 0, 10 and 20. The client sends the zero explicitly.

## Restoring measurements

The reducer expects complete output directories including each SHA-256 manifest. The four control checksums are pinned in [the reducer](../benchmarks/sglang_report.py).

| Argument | Source |
|---|---|
| `--pressure` | [Phase 2B initial archive](../results/2026-12-11-l4-cache-pressure/provenance.json) with all pressure arms, native BF16 and LMCache connector measurements |
| `--retry` | Phase 2B earlier-engine cache-off retry used only for the connector comparison |
| `--prefill` | [Phase 3 consolidated archive](../results/2026-12-09-l4-prefill/report.md#reproduction-and-archive) |
| `--scheduling` | [Phase 4 scheduling archive](../results/2026-12-09-l4-scheduling/report.md) |

Run the reducer from the repository root. Supply the restored paths in the environment variables below. Use a fresh tracking directory for each MLflow export.

```bash
uv run --frozen python benchmarks/sglang_report.py "$SGLANG_OUT" .lab/phase10-tables \
  --pressure "$PRESSURE_OUT" --retry "$OLD_OFF_OUT" \
  --prefill "$PREFILL_OUT" --scheduling "$SCHEDULING_OUT"
uv run --frozen --extra trial python benchmarks/sglang_figures.py \
  .lab/phase10-tables --tracking .lab/phase10-tracking
```

## Which controls match

- **Pressure.** The [same ordered trace](../benchmarks/pressure_cases.py) requests a letter from a 1,024-token record with a fresh 32-token suffix. All 360 offers count. Reuse divides device plus host tokens by the offered shared tokens. A full miss after a previous visit differs from a compulsory first use. Goodput counts correct first tokens within 150 ms per second of timed groups. The independent 4K probes compare the same input digests. SGLang evicts prefixes with intervening traffic. Phase 2B reset vLLM's GPU cache explicitly and used an earlier engine build for LMCache.
- **Prefill.** The [Phase 3 payloads](../benchmarks/prefill_contention.py) provide the same chat messages and long token sequences. The native client renders the short chat with the checkpoint template. Check the message digest and 112-token count. The long prompts are paired by exact token IDs. The 24-token barrier is relative to observed progress. Its wall time depends on the engine. The [window calculation](../benchmarks/prefill_report.py) includes gaps crossing the release and last incoming first token. Gaps between two single-token deliveries enter p95. Coalesced deliveries still contribute to the worst stall.
- **Scheduling.** The [Phase 4 trace](../experiments/scheduling.json) fixes input IDs, 24 release offsets per repeat, seed state, class deadlines and output lengths. All requests dispatch directly to the server. Time to first token includes delay from scheduled arrival. An offer waiting over 30 seconds counts even if its deadline is longer. A request marked seeded can lose its prefix under load. Report actual hits separately. Token-ID changes on the unlabeled burst and scheduling prompts measure reproducibility only.

SGLang's [server arguments](https://docs.sglang.io/docs/advanced_features/server_arguments) distinguish the maximum prefill chunk, the prefill batch limit and enabling mixed batches. vLLM budgets total scheduled tokens. The same integer therefore cannot guarantee identical batch shapes. [HiCache](https://docs.sglang.io/docs/advanced_features/hicache_design) adds a host tier to the prefix tree. Serving a GPU-resident prefix through that server does not by itself demonstrate a host read.
