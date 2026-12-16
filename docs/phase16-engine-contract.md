# Phase 16 · Replaying the engine comparison

[Live results](../results/2026-12-12-l4-engine-contract/report.md) · [CPU profile](../results/2026-12-12-engine-contract/report.md) · [Live design](../plans/phase16-live.md) · [Workload and transport](../benchmarks/contract_trial.py) · [Checks and reduction](../benchmarks/contract_report.py)

## Compare the paths

The experiment keeps chat at the public boundary. Inside the frontend, `translate` renders one user turn and tokenizes it. The frontend wraps the versioned generation request and trusted dispatch metadata with a finite set of exact legal strings. `bind` validates that envelope, passes IDs to the engine and binds the escaped alternatives to its native constrained decoder. The tier, scope and deadline stay with the dispatcher. These fields are never inferred from model output.

| Path | vLLM | SGLang |
|---|---|---|
| Chat | Chat completions with structured outputs | Chat completions with regex |
| Tokens | Completions with prompt IDs and structured outputs | Native generation with input IDs and sampling parameters |
| Bare | Same token path without the regex | Same token path without the regex |

The third arm is an intentional control. A production request that specifies an unsupported constraint must fail. The live `finite-text-v1` profile rejects the offline profile's exact token grammars because text constraints can permit other tokenizations. See the [vLLM structured outputs guide](https://docs.vllm.ai/en/stable/features/structured_outputs/) and [SGLang structured outputs guide](https://docs.sglang.io/docs/advanced_features/structured_outputs) for the two bindings.

## Reproduce

The [offline replay](../results/2026-12-12-engine-contract/report.md) requires neither a live provider nor GPUs. `make check` also exercises both payload builders, stream errors, scope and profile rejection, scoring and the isolated source archive.

For an explicitly authorized live experiment use the [paired lab procedure](phase14-disaggregation.md#live-procedure). Run `make live-phase16` on the idle pair, within the original cutoff. The workers run different engines locally and never route to one another. Each worker uses the shared GPU lock. For an incomplete engine retain its diagnostic archive and run only `scripts/lab live-phase16 vllm` or `scripts/lab live-phase16 sglang` while authorization and time remain. Never restart the timers. Restore and compare the source archive, check both worker manifests, then release the lab and verify teardown as in the paired procedure.

From the repository root, pass the restored paired run directory or directories in collection order. The reducer verifies both closed inventories, the source and model identities, and a single successful capture per engine.

```bash
uv run --frozen python benchmarks/contract_report.py .lab/phase16/tables ".lab/$RUN"
```

The portable score tables omit prompts, token arrays, model text and private identifiers. In `offers.csv`, an empty difference field means equality only when that comparison is available. Character and ID offsets are one-based. The `cross-engine.csv` comparison uses the two token paths. Fields `first_ms` and `gap_ms` measure visible events. Fields `first_id_ms` and `id_gap_ms` include any returned stop ID. Empty cache fields mean unavailable. `summary.csv` reports each repeat and pooled observations. `controls.csv` covers first grammar use, reuse, the conflicting prompt and responses after disconnect. A follow-up completion alone cannot establish the exact time the engine reclaimed the cancelled slot.
