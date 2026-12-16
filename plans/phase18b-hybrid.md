# Phase 18B · Fall back to recent demand when forecasts miss

The [Phase 18 simulation](../results/2026-12-12-simulated-planning/report.md) favored a seasonal forecast on recurring demand. A six-hour shift reversed that gain. Test whether a causal switch keeps the recurring benefit and limits the damage when the forecast goes stale. Freeze the [rules and demand seeds](../experiments/hybrid-planning.json) before scoring. Use local CPU only, up to one CPU hour and 500 MiB for private replays. No deployment, GPU or change to the original experiment.

## What can change

Use the unchanged Phase 18 optimizer, tier weights, 15-minute intervals, four-interval horizon, historical training costs, model counts and full switch delay. Change only which demand estimate enters the optimizer. A switch of policy never cancels a model move, resets a queue or teleports a worker. Within-model changes at drained boundaries remain free.

- Start each test day on seasonal forecasts. Keep issuing a seasonal prediction for the next interval even while following reactive plans. After the interval completes, compare the prediction with the **offered** demand level in each of the four pools, before admission. Use the mean of absolute errors across pools and the last two completed intervals. Require a full window. Each pool contributes equally in level units.
- At error at least 0.50, use persistence from the next boundary. Return to seasonal planning after two consecutive full windows at or below 0.25. An intervening higher error resets that count. For the single-threshold diagnostic, leave below 0.50. Threshold ties stay reactive. A gap or repeated observation is invalid.
- Keep the static, reactive and seasonal joint controls. Test one- and four-interval windows and a two-interval rule without hysteresis as diagnostics. Never select a new primary rule from scored data.

## Paired evaluation

Use 12 fresh seeds. Each seed has three prior training days and one scored day. Cross every demand path with all three existing held-out service orderings. Use the mean over those orderings per seed, then the median of paired seed differences. This is 12 demand samples per scenario. The three orderings are sensitivity checks. Keep the [previous error record](../results/2026-12-12-simulated-planning/validation.csv), especially the 50.28% median decision p95 error. Demand is synthetic, and bursts do not share state.

1. On recurring demand, stay within one weighted score point of seasonal planning or better on at least nine days. On the six-hour early shift and unpredictable hourly profiles, stay within one point of reactive or better **and** beat seasonal by at least two points on the same nine or more days per scenario. In each primary scenario require pooled interactive and urgent attainment within two points of or better than its retention control.
2. On a temporary four-hour disruption starting at hour six, enter fallback within 30 minutes and return within one hour after recovery on the same nine or more days. Require a new fallback event during the disruption and a reactive state when the disruption ends. Count missing transitions as failures. Report time spent in reactive mode, false entries on recurring demand, model moves and unavailable worker-hours.
3. Report shorter bursts, a later peak, slower switches, six workers, service cost error and arrival jitter separately. Preserve original denominators, all registration work and per-tier outcomes. A failure remains a failure. No claim of general production safety.

Verify source and table hashes against Phase 18. Reproduce its original control schedules. Audit supply including pending transitions, equal offers, deadline accounting and deterministic replay. Test for future leakage, repeated observations, incomplete recovery, exact thresholds and an in-flight move when changing mode.
