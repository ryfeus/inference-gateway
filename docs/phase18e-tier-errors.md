# Phase 18E · Replay the tier error simulation

[Results](../results/2026-12-14-simulated-tier-errors/report.md) · [Frozen design](../plans/phase18e-tier-errors.md#frozen-trial) · [Cases and seeds](../experiments/tier-errors.json) · [Detector](../benchmarks/tier_errors.py) · [Scoring](../benchmarks/tier_errors_report.py)

Run locally with Python 3.12 from the repository root. The inputs are the frozen [Phase 18 service cells](../results/2026-12-12-simulated-planning/bursts.csv), historical planning configurations and [Phase 18D interventions](../experiments/persistent.json). No provider calls, credentials or GPU are needed.

```bash
out=.lab/phase18e/reproduction
ref=results/2026-12-14-simulated-tier-errors
uv run --frozen python -m pytest tests/unit/test_tier_errors.py
uv run --frozen python benchmarks/tier_errors_report.py "$out"
for file in days.csv events.csv alarms.csv tiers.csv summary.csv verdicts.csv provenance.json; do
    cmp "$out/$file" "$ref/$file" || exit 1
done
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/tier_errors_figure.py "$out"
```

The figure is optional. Fonts can vary across systems. The [provenance file](../results/2026-12-14-simulated-tier-errors/provenance.json) includes the digest of the private decision archive. Use the same Python and compression environment to reproduce its bytes. For a second run, choose a different output directory and compare the two archives with `cmp`.

## Read the comparisons

- `persistent` adds per-tier evidence to `selective` (immediate 0.75). The other hybrid controls are `hybrid` (30 minutes), `fast` (15 minutes), `slow` (60 minutes), `single_threshold` (30 minutes with a single threshold) and `capped` (at most two entries using the fast signal). The [original rules](../experiments/hybrid-planning.json) and [switching controls](../experiments/switching.json) remain fixed. `forecast_joint` is seasonal. `static` uses a trained fixed layout. `reactive` uses the most recent demand.
- Join `days.csv`, `events.csv` and `alarms.csv` on scenario, seed and policy. The 96 decisions span midnight to midnight. Across scenarios, four flat controls share the scored demand of their same-seed recurring day. Use both history and demand hashes to distinguish the 920 cases. Each covers 15 minutes. For the six primary changes and seven sensitivities use the onset and return offsets in `events.csv`. Blank values mean a qualifying transition was absent. The transition fields in `days.csv` describe the large-shift controls. The first observation affects only the next decision.
- For the noise probes the same seed supplies the flat control. `alarms.csv` compares slots 49 through 60, the decisions following observations 48 through 59. Unique entries occur only on the probe day and displaced entries only on its flat counterpart. Their difference gives the net change. The window score instead covers the offers in slots 48 through 59.
- `summary.csv` compares the mean score over three orderings within a seed and then takes medians of paired differences. Day and window scores use the same schedule. Protected tier differences compare with seasonal for recurring demand and reactive otherwise. `tiers.csv` pools offers for each tier and divides wins by total simulated seconds for the rate. Count each scope separately. `verdicts.csv` evaluates all hybrid controls and marks the predeclared candidate.
- Each line of `decisions.jsonl.gz` gives one [daily schedule](phase18b-hybrid.md#reconstruct-a-decision). For the candidate, `runs[t]` contains the four run lengths and four signed sums available at decision `t`, in interactive, batch, urgent and regular order. Reconstruct the score from `cells[ordering][t]` by looking up the four cell IDs and weighting their wins per offer 2, 1, 2 and 1. For pooled counts, multiply each cell's counts by its number of bursts.

## Locate the interactive loss

The timing breakdown in the report is a post-run diagnostic. This example reads the private replay above and counts the first interval, second interval and remaining fourteen separately. It uses one ordering for layout counts because all three share the same decisions.

```bash
uv run --frozen python - "$out/decisions.jsonl.gz" <<'PY'
import csv, gzip, json, sys
from collections import Counter

with open("results/2026-12-12-simulated-planning/bursts.csv") as source:
    cells = {int(c["cell"]): c for c in csv.DictReader(source)}
wins, offers, single = Counter(), Counter(), Counter()
with gzip.open(sys.argv[1], "rt") as source:
    for line in source:
        record = json.loads(line)
        policy = record["day"]["policy"]
        if record["day"]["scenario"] != "interactive_one":
            continue
        for rep, order in enumerate(record["cells"]):
            for t in range(4, 20):
                cell = cells[order[t][0]]
                key = policy, min(t - 4, 2)
                wins[key] += int(cell["wins"]) * int(cell["bursts"])
                offers[key] += int(cell["offered"]) * int(cell["bursts"])
                single[key] += int(rep == 0 and cell["workers"] == "1")
for policy in ("reactive", "persistent", "selective"):
    for period in range(3):
        key = policy, period
        print(policy, period, wins[key], offers[key], single[key])
PY
```
