# L4 simulation after Phase 22

**Use the updated profile for aggregate delivery on the tested bursts. Keep reactive planning as the baseline.** The new model was within two timely responses of EC2 in each comparison. It still missed long waits for individual routing requests.

This exploratory analysis reuses the [Phase 22 measurements](../2026-12-14-l4-validation/report.md). We knew the results during development. For each of three hosts, we estimated generation costs and model switch times from the other two, then predicted the excluded host's order. A fresh experiment would be needed to test generalization.

## How many requests met both deadlines?

| Pairs per burst | Starting cache | Original | Updated | EC2 |
|---|---|---:|---:|---:|
| 4 | Reset | 22/24 | 22/24 | 24/24 |
| 4 | Immediate reuse | 22/24 | 24/24 | 24/24 |
| 8 | Reset | 12/48 | 31/48 | 33/48 |
| 8 | Immediate reuse | 12/48 | 47/48 | 46/48 |

At eight pairs after reset, the pooled delivery error fell from 43.75 to 4.17 percentage points. The prediction disagreed on eight individual outcomes. It gave routing 12/24 and interactive generation 19/24, against 15 and 18 measured. With immediate reuse, routing p95 time to first token was **0.15 s predicted and 20.62 s measured**. Two of 24 routing requests waited more than 24 seconds on EC2. The simulation produced one such stall. With so few requests, this difference changes the interpolated p95 sharply.

[Per-request clocks and outcomes](offers.csv) · [Class results](service.csv) · [Timing estimates](profiles.json)

## What changed in the model?

The [event simulator](../../benchmarks/fleet_sim.py) advances a clock through arrivals, queueing, prompt processing, token generation and completion. It accounts for shared batches and memory use. The [planner](../../benchmarks/fleet_planner.py) uses the resulting service rates to choose worker allocations over four 15-minute intervals. Neither component runs a language model.

The [new profile](../../benchmarks/l4_profile.py) estimates two values per cache condition, pooling both loads. Each pair contains a 4K routing request and an 8K interactive request. Pairs arrive one second apart.

1. The later first token of the opening pair estimates combined prompt processing time. After reset, scale the original costs by this time divided by the original cold pair cost. Keep within-burst prefix sharing. For immediate replay of identical prompts, approximate two near-full hits with two equal single-step lookups. The original memory reservation stays in place. This scenario assumes reuse and does not predict which blocks survive.
2. Simulate the continuously busy burst once. Subtract modeled prompt processing from both measured and simulated drain times. Their residual ratio scales decode steps. Use the median of each parameter across training bursts. The fit never reads win labels.

For mixed-model simulations with weights staged locally, the median move cost across all hosts is 213.222 seconds to Qwen and 22.789 seconds to Decider. The discrete-event model uses those directions for routing estimates and worker availability. The interval planner rounds the longest training move up to one interval. Initial staging is separate.

## Planning and decision tails

We regenerated the two calibrated training rates using the original Phase 18 training orders. We scored those two placements with the excluded host's measurements. Other tiers, higher loads and multi-worker placements retain simulated service. The eight-worker demand days remain synthetic.

| Demand | Forecast minus reactive after reset | With immediate reuse |
|---|---:|---:|
| Recurring | +1.75 points | +2.03 points |
| Peak six hours early | −8.47 points | −9.72 points |

Only recurring demand with immediate reuse passed the original gain and protected-tier criteria, with qualifying gains on two of three days. Reuse always followed the same burst in the live test. That narrow result does not justify switching policies. [Policy days](planner/policy-days.csv) · [Rankings and criteria](planner/policies.csv)

For decision latency, the [diagnostic replay](../../benchmarks/l4_decisions.py) uses each worker's isolated [service probes](../../experiments/l4-decision-probes.csv) and three complete Phase 13 admission-delay traces per workload and condition. Each delay consumes the original deadline budget. The forecast has no access to the target ramp's observed admission order. We compare the median of three predicted p95 values with each live ramp's nearest-rank p95.

| Registration timing | Ramps | Scheduled median error | With historical delays | Worst error with delays |
|---|---:|---:|---:|---:|
| Simultaneous | 18 | 29.56% | 24.51% | 175.56% |
| Early or late | 36 | 2.99% | 4.08% | 93.80% |
| Omitted | 18 | 6.10% | 7.86% | 17.16% |

Keep scheduled predictions as the control. Simultaneous starts still miss the 20% target. The [scenario ranges](decision-errors.csv) show sensitivity to delays without a coverage guarantee. The live forwarding differences also include changes to backend order, so the profile applies no fixed gateway surcharge.

## Run it locally

From the repository root, use Python 3.12 and the committed inputs. The original replay commands retain their historical settings.

```bash
uv run --frozen python benchmarks/l4_report.py .lab/l4-replay
```

For an individual burst, use the fit from all three hosts or specify `load_profile(holdout=0)` to exclude one host. The `StagedSimulation` example configures only the move costs for a mixed workload.

```python
from fleet_calibration import Curves
from l4_profile import StagedSimulation, load_profile
from planning_workloads import burst

base = Curves()
profile = load_profile()
offers = burst(base, "interactive", level=2, repeat=0, train=False)
run = profile.simulate(base, offers, "cold")
print(sum(job.won for job in run.jobs.values()), len(run.jobs))
mixed = StagedSimulation(base, ["dec", "gen"], profile.switch_ms)
```

Run Python examples with `PYTHONPATH=benchmarks`. For an optional probe rebuild, call `l4_decisions.export_probes(derived, dest)` with the private Phase 22 replay directory and a new CSV path. It checks the worker manifest references, fixture and lengths before exporting timing controls.

[Analysis scope](../../plans/l4-simulation.md) · [Inputs and output checksums](provenance.json) · [Regression tests](../../tests/unit/test_l4_profile.py)
