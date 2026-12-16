# Phase 18B · Replay the hybrid planner

[Results](../results/2026-12-12-simulated-hybrid/report.md) · [Criteria](../plans/phase18b-hybrid.md) · [Seeds and rules](../experiments/hybrid-planning.json) · [Original service model](phase18-fleet-planning.md)

Run from the repository root with Python 3.12. The experiment reads the frozen [Phase 18 service table](../results/2026-12-12-simulated-planning/bursts.csv) locally. No credentials, GPUs or provider calls are required.

```bash
out=.lab/phase18b/replay
ref=results/2026-12-12-simulated-hybrid
uv run --frozen python benchmarks/hybrid_report.py "$out" --archive "$out/decisions.jsonl.gz"
for artifact in summary.csv days.csv tiers.csv profiles.csv provenance.json; do
    cmp "$ref/$artifact" "$out/$artifact" || exit 1
done
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/hybrid_figure.py "$out"
```

The final command is optional. Fonts can change rendering. The [replay](../benchmarks/hybrid_report.py) verifies the original inputs, service table and result hashes. It reconstructs all three original control policies across ten scenarios and three days, including worker availability, moves, service cells and scores. To regenerate the underlying burst measurements separately, follow the [Phase 18 procedure](phase18-fleet-planning.md).

## Reconstruct a decision

The [planner](../benchmarks/hybrid_planner.py) only receives the training surface and demand available at the boundary. It commits the decision before observing that interval's offers. Reactive mode continues to measure the seasonal forecast. For the primary rule, sum absolute errors across four tiers and two completed intervals and divide by eight. Enter at 0.50 or higher, exit after two consecutive windows at 0.25 or lower. In the single-threshold comparison, a tie stays reactive.

Each line of the private gzip file represents one policy and day. Use `actual[t]` for the four offered demand levels, `steps[t]` for the signed move toward generation, ready generation and decision counts, reactive flag and error known at dispatch. The error is null before the window fills and for controls. `cells[order][t]` references the four service rows in tier order. Multiply counts by each row's burst count when reconstructing offers. A second worker ledger checks each delayed arrival and all unavailable worker-hours.

## Read the four tables

- [days.csv](../results/2026-12-12-simulated-hybrid/days.csv) contains 12 seeds × 11 scenarios × 7 policies. Each daily score averages three service orderings. The demand digest identifies matched offers. Detection counts 15-minute intervals from disruption onset to a new entry strictly inside it. Recovery counts from the end to the first exit, provided fallback was active in the last disrupted interval. A blank means no qualifying transition.
- [summary.csv](../results/2026-12-12-simulated-hybrid/summary.csv) pairs days by seed. Differences are in percentage points. Moves and lost hours are daily medians. Entries are totals across the 12 days. The reactive percentage pools all 1,152 decisions. The protected margin is the smaller pooled difference across interactive and urgent tiers. A score pass requires both that margin and the retained-day count. The temporary test separately requires at least nine qualifying recoveries.
- [tiers.csv](../results/2026-12-12-simulated-hybrid/tiers.csv) pools service counts over all days and orderings, including cold registration work. Divide successful offers by all offers for attainment. The useful rate divides successes by 36 simulated days in seconds. The repeated orderings add no independent demand samples.
- [profiles.csv](../results/2026-12-12-simulated-hybrid/profiles.csv) breaks the early peak and the three bounded disruptions into 15-minute intervals for the reactive, primary and fast rules. Mode counts are out of 12 days. Interactive offers and successes pool the three orderings and reconcile with tier totals.
