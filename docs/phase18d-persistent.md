# Phase 18D · Replay the persistent shift tests

[Results](../results/2026-12-12-simulated-persistent/report.md) · [Criteria](../plans/phase18d-persistent.md) · [Seeds and changes](../experiments/persistent.json) · [Phase 18C controls](phase18c-switching.md)

Run on local CPU from the repository root with Python 3.12. All measurements are already in the repository. No provider credentials or GPUs are required.

```bash
out=.lab/phase18d/replay
ref=results/2026-12-12-simulated-persistent
uv run --frozen python benchmarks/persistent_report.py "$out"
for file in days.csv events.csv tiers.csv summary.csv verdicts.csv provenance.json; do
    cmp "$ref/$file" "$out/$file" || exit 1
done
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/persistent_figure.py "$out"
```

The final step is optional. Local fonts can affect the chart. The [replay](../benchmarks/persistent_report.py) checks the Phase 18–18C hashes and reuses the [unchanged planner](../benchmarks/switching.py). The candidate is `selective`. The 15-minute comparison at 0.50 is `fast` and the 30-minute one is `hybrid`. All use the same simulated service costs. See the [original model](phase18-fleet-planning.md) for scheduling, weights and deadlines.

## Reconstruct the intervention

For each seed, add the case's four integer offsets to the recurring day's observed levels from `start` inclusive to `end` exclusive. Slot zero is midnight. Each slot lasts 15 minutes. The script rejects out-of-range levels. For a given policy and seed the full assignment up to and including the start decision must match the unshifted plan. The optimizer receives no case label.

- [events.csv](../results/2026-12-12-simulated-persistent/events.csv) gives one row per injected case, seed and policy. Detection and return are in slots relative to onset and end. A blank denotes no eligible transition. Subtract coincident entries from raw early entries. Coverage counts active decisions during the entire change, including the initial decision. The full response test requires timely entry, sufficient coverage including the final interval and timely return together.
- [days.csv](../results/2026-12-12-simulated-persistent/days.csv) and [tiers.csv](../results/2026-12-12-simulated-persistent/tiers.csv) separate the affected window from the whole day. Window scores reuse exactly the decisions and cells from that slice of the day. Scores average orderings within a seed. Tier counts pool offers across all orderings.
- [summary.csv](../results/2026-12-12-simulated-persistent/summary.csv) uses window scores for injected cases and daily scores for historical controls. Protected tier differences use seasonal as reference on recurring demand and reactive elsewhere. [verdicts.csv](../results/2026-12-12-simulated-persistent/verdicts.csv) counts only the six primary changes toward adoption, with the original control verdict separate.

The private `decisions.jsonl.gz` archive uses the [Phase 18B step format](phase18b-hybrid.md#reconstruct-a-decision). To check interactive allocations, select `interactive_one` and join `cells[0][t][0]` to `cell` in [bursts.csv](../results/2026-12-12-simulated-planning/bursts.csv) for slots 4 through 19. Count rows with one worker per policy. One ordering suffices for allocation counts because all three orderings use the same schedule.
