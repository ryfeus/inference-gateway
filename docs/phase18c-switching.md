# Phase 18C · Replay the 15-minute switching test

[Results](../results/2026-12-12-simulated-switching/report.md) · [Acceptance criteria](../plans/phase18c-switching.md) · [Frozen seeds](../experiments/switching.json) · [Phase 18B replay](phase18b-hybrid.md)

From the repository root with Python 3.12, use local CPU and the checked-in service table. No credentials, provider calls or new model downloads are needed.

```bash
out=.lab/phase18c/replay
ref=results/2026-12-12-simulated-switching
uv run --frozen python benchmarks/switching_report.py "$out"
for artifact in days.csv tiers.csv summary.csv verdicts.csv provenance.json; do
    cmp "$ref/$artifact" "$out/$artifact" || exit 1
done
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/switching_figure.py "$out"
```

Rendering is optional and depends on installed fonts. The [replay](../benchmarks/switching_report.py) checks the prior two phases' hashes and control assignments. It rejects reused seeds, demand days seen in either prior experiment and duplicate days within a scenario. Timing and capacity stress cases deliberately share demand with the corresponding baseline. The compressed decision archive stays under `.lab/`. Its format matches [Phase 18B](phase18b-hybrid.md#reconstruct-a-decision).

## Read the evidence

- [verdicts.csv](../results/2026-12-12-simulated-switching/verdicts.csv) keeps the primary candidate `fast` separate from the 30-minute control `hybrid`, the two-entry `capped` rule and the higher threshold `selective`. The four service and recovery tests and both noise limits must pass together. At most 192 of the 3,840 recurring slots can be reactive.
- [days.csv](../results/2026-12-12-simulated-switching/days.csv) gives scores by held-out ordering and the mean for each day. Group by seed for paired comparisons. Count entries on recurring days regardless of whether a worker physically moves. Suppressed entries count the uncapped detector's episodes beyond two. The [planner](../benchmarks/switching.py) checks that capped and original decisions match through the second episode and that the underlying error signal stays identical.
- [summary.csv](../results/2026-12-12-simulated-switching/summary.csv) gives median paired differences, total entries and exits, and median worker costs. Protected margins use seasonal as reference for recurring demand and reactive elsewhere. For bounded events, `detected_days` counts timely new entries and `recovered_days` requires both timely detection and return. Pre-existing fallback gets no credit. The four-hour event names `morning`, `temporary`, `midday` and `evening` begin at 02:00, 06:00, 12:00 and 18:00.
- [tiers.csv](../results/2026-12-12-simulated-switching/tiers.csv) preserves counts across every offer, including failures and separate registration costs. Each policy uses the same three service orderings per seed. The denominator for throughput is 120 simulated days in seconds per scenario and policy.

To check when the cap was exhausted, read the evening `capped` records in `decisions.jsonl.gz`. The fourth field of each step is the reactive flag. Multiply the index of the second false-to-true transition by 15 to obtain minutes after midnight.
