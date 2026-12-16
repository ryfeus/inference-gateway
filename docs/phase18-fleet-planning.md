# Phase 18 · Replaying the forecast experiment

[Results](../results/2026-12-12-simulated-planning/report.md) · [Criteria](../plans/phase18-fleet-planning.md) · [Scenario file](../experiments/fleet-planning.json) · [Service model](phase12-simulation.md)

## Run locally

Use Python 3.12 from the repository root. All input measurements are in the repository. No provider credentials, downloaded models or infrastructure are involved.

```bash
out=.lab/phase18/replay
uv run --frozen python benchmarks/planning_report.py "$out" --archive "$out/outcomes.jsonl.gz"
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/planning_figure.py "$out"
for artifact in bursts comparison forecast runs tiers timeline validation; do
    cmp "results/2026-12-12-simulated-planning/$artifact.csv" "$out/$artifact.csv" || exit 1
done
cmp results/2026-12-12-simulated-planning/provenance.json "$out/provenance.json"
```

For a second analysis of the same local artifacts, append `--reuse-bursts` to the first Python command. Use a fresh directory after changing any calibration inputs. The private compressed file contains one line per burst layout with individual simulated outcomes. The report checks each offer identity, status, timing and deadline against the regenerated input. [Provenance](../results/2026-12-12-simulated-planning/provenance.json) records its digest, the seven public tables and the input file hashes. Figure rendering depends on local fonts.

## Two time scales

[The workload builder](../benchmarks/planning_workloads.py) materializes a service table using the unchanged [Phase 12 simulator](../benchmarks/fleet_sim.py). A cell has one to five eligible workers, with either all workers serving whole requests or an integer split between processing stages. One to five is the feasible range after reserving one worker for each of the other three pools. Within each burst, route by predicted completion. Use the measured service curves, original capacity limits and a simulated independent link per tier at 25 Gbit/s unless varied.

| Pool | Work per demand level in one burst | Time between bursts |
|---|---|---:|
| Interactive | Four pairs of Phase 5 routing and interactive requests | 180 s |
| Batch | Two pairs of Phase 5 background and offline requests | 900 s |
| Urgent | Two groups of 48 urgent Phase 8.6 questions, plus seven registrations total | 45 s |
| Regular | Two groups of 48 regular questions, plus seven registrations total | 45 s |

Multiply by demand level 1–4. Release generation pairs every second within a burst, sampling each class in shuffled cycles. Decision groups alternate handoff and verification, preserve release offsets, deadlines, cancellations and Phase 9C label masks, and start 7 ms apart. Distribute registrations between tiers by parity and shuffle simultaneous admissions. Each burst starts with an empty cache, and its entire drain must fit the indicated spacing. Within a 15-minute interval, reuse that burst's results 5, 1, 20 or 20 times respectively. A repeated burst represents fresh requests with independent state keys. The repeats scale demand. They add no independent statistical evidence.

The planner uses the mean on-time fraction over three calibration orderings for each cell. Evaluation uses three separately seeded orderings of the same workload families. Input hashes must match across layouts and differ between calibration and evaluation. The stress cases reuse calibration unchanged. Service scaling changes compute costs, the slow link changes transfer time and jitter adds 0–25 ms to each release. Cold registrations are scheduled, consume queue space and have their own success counts.

## Planning and scoring

[The planner](../benchmarks/fleet_planner.py) uses a discrete four-level demand profile per pool. Each day's eight three-hour segments receive independent perturbations by one level with 15% probability, clamped to the allowed range. The shifted test starts six hours later in the profile, bringing the interactive peak forward. The unpredictable test draws a fresh base profile each hour. The same seed supplies identical demand across policies. The first three days provide training history. Only the fourth day is scored.

At each boundary the planner can start one move in either direction or hold. A positive move transfers a decision worker to generation. For a two-interval move, the donor vanishes immediately and the recipient becomes available 30 minutes later. Multiple workers can be in transit at once. Each side always retains two ready workers. No move starts if its benefit would arrive after the horizon. A dynamic program enumerates remaining capacity and in-flight moves. For each model it chooses the best feasible allocation across tiers, then full replicas or a stage split within each tier. It can leave excess workers unused. Ties favor fewer changes of model.

Only the offline upper bound sees the day's full demand and realized service. The planner labeled `forecast_model` divides each model's workers approximately equally between its tiers, assigning any odd worker to the higher-priority pool. `forecast_tiers` optimizes that division while using full replicas. `fixed_models` can change tiers and roles while retaining trained model counts. Reactive and joint forecast policies use all choices with different demand estimates.

[The report generator](../benchmarks/planning_report.py) produces the following evidence.

- In `bursts.csv`, `split=0` means full replicas. A positive number counts prefill or state-encoding workers. The remaining workers perform decode or question evaluation. Times are milliseconds.
- In `timeline.csv`, the four pool columns reference `cell` in `bursts.csv`. Each interval satisfies ready workers plus switching workers equals total supply. Idle counts are unassigned ready workers. They exclude time between bursts.
- In `forecast.csv`, the start of each predicted interval is 0, 15, 30 or 45 minutes ahead. The last covers minutes 45–60. Divide summed absolute errors by summed actual demand levels for a combined weighted absolute percentage error. Forecasts never cross the end of the scored day.
- In `tiers.csv`, counts include all repetitions of the appropriate burst. Rates use the whole day. The split and role columns are interval counts and worker-intervals. Each `runs.csv` row charges the entire fleet once. The service error compares predicted and realized attainment on the chosen layouts holding the observed demand level fixed.
- In `comparison.csv`, differences are joint forecast minus each named policy on each seed, then the median. Protected margins use pooled successes and offers. `validation.csv` preserves the prior simulator calibration checks, including its original decision tail miss.
