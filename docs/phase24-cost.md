# Phase 24 · Replay unit costs

[Contract](../plans/phase24-cost.md) · [Tables](../results/2026-12-14-cost/report.md) · [Sources](../results/2026-12-14-cost/provenance.json)

Run `make phase24` from the repository root in the trial environment. The alias `make live-phase24` also runs locally. Neither uses AWS. Combine the [eight historical phases](../experiments/cost-observations.csv.gz) with the [Phase 23 ledger](../results/2026-12-14-l4-batching/costs.csv). The price reducer checks the ledger hash, both worker manifests and exit codes, original clocks and teardown record before recomputing unit costs. It checks identities, repeat coverage, pooled counts and group clocks and writes the tables, figure and provenance to `.lab/24/replay`. The combined analysis covers 15 worker manifests and 376 finished local MLflow runs, one per pooled policy and workload. The original 246 historical runs remain separate.

For Phase 23, first [replay both archives](phase23-batching.md) and compare the resulting `costs.csv` with the published ledger. The archive extractor below rebuilds the eight historical inputs. The final comparison covers all nine phases.

## Rebuild from restored evidence

Place the original worker output directories with their [pinned manifests](../experiments/cost-archives.json) anywhere under `.lab`. Use the tokenizer at `.lab/17a/tokenizer.json` and the private Mooncake window at `.lab/17a/replay.json`. Keep both outside source control. Rebuild in a separate path.

```bash
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/cost_report.py \
  .lab/24/audit --archives .lab --observations .lab/24/audit.csv.gz
cmp .lab/24/audit.csv.gz experiments/cost-observations.csv.gz
cmp .lab/24/audit/costs.csv results/2026-12-14-cost/costs.csv
```

The [extractor](../benchmarks/cost_archives.py) verifies every file on both hosts for paired trials, including source controls on the unscored worker. It reuses the original failover and replication scorers. It counts the intervention time once and awards no output for trigger, priming, copying or abandoned jobs. Phase 14 uses only the shapes with registered deadlines. Phase 15 single-token completion supplies the first-token observation. There is no inter-token gap for a one-token answer. Phase 17B serial interventions stay separate. In Phase 19 one trace contains both the refusal and any authorized recovery. A single target earns at most one win.

Pooled p95 values use individual observations, never repeat percentiles. Gaps are between nonempty delivery events, including coalesced deliveries. Phase 3 runs from first incumbent dispatch or scheduled solo release to last completion. Phase 1 uses elapsed group time, including release delay. Other phases retain original group drains including the Phase 5 offered horizon. The 12/45 second retrospective score uses scheduled arrival where present and dispatch otherwise. Class clocks span the complete groups in which that class appeared. Serving costs exclude setup and use full elapsed instance time, even while idle. The separate lifecycle ceiling includes the entire verified provisioning window. The original deployments were removed. There was no new deployment for this analysis.
