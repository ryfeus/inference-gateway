# Phase 18 · When should a fleet move workers ahead of demand?

**Keep reactive planning as the baseline.** On three simulated days with recurring demand, planning an hour ahead gained a median **1.52 percentage points** over reacting to the last interval. When demand arrived six hours early, the same forecast lost **9.21 points**. The forecast failed the threshold for switching policies. Moving workers between models also failed its separate test.

[Main findings](../README.md) · [Predeclared criteria](../../plans/phase18-fleet-planning.md) · [CPU replay](../../docs/phase18-fleet-planning.md) · [Input and result hashes](provenance.json)

## What the planner chose

Every 15 minutes the planner divided eight simulated L4s between generation and typed decisions. It also assigned service tiers and chose full replicas or separate processing stages. Changing a worker's model took it offline for 30 minutes. Changing its role or tier within the same model was free between drained bursts. Every policy began with the same trained model counts.

The score gives equal weight to each interval. Inside an interval it weights interactive generation and urgent decisions twice as heavily as batch generation and regular decisions. Generation counts only if both first-token and completion deadlines hold. Decisions must be correct and on time. A rejected or withdrawn request still counts as an offer. The tables separate this weighted score from pooled request success rates.

![Paired differences in weighted score across ten simulated scenarios and interactive workers assigned when the peak arrived six hours early](planning.png)

## Recurring demand

The forecast used the median for the same time of day over the preceding three synthetic days. The reactive planner repeated the latest observed demand. Both used the same exact optimizer, four-interval horizon, training service estimates and switch limits.

| Policy | Day 1 | Day 2 | Day 3 | Median score | Median moves/day | Unavailable worker-hours/day, median |
|---|---:|---:|---:|---:|---:|---:|
| Fixed layout learned from history | 72.84 | 70.77 | 72.61 | 72.61 | 0 | 0 |
| Reactive, all choices | 74.46 | 72.52 | 74.15 | 74.15 | 5 | 2.5 |
| Forecast models, balanced tiers | 73.23 | 71.68 | 73.35 | 73.23 | 4 | 2.0 |
| Forecast models and tiers, full replicas | 74.95 | 71.24 | 73.50 | 73.50 | 1 | 0.5 |
| Forecast tiers and roles, fixed model counts | 74.69 | 72.56 | 74.32 | 74.32 | 0 | 0 |
| **Forecast all choices** | **76.81** | **73.49** | **75.67** | **75.67** | **3** | **1.5** |
| Offline upper bound with future demand and service known | 78.18 | 74.93 | 76.77 | 76.77 | 4 | 2.0 |

**Only one day cleared the two-point target against both primary controls.** The joint forecast beat the fixed layout by a median 3.06 points. Its paired gains over reactive planning were 2.35, 0.97 and 1.52 points. Both protected tiers cleared their guardrails. Allowing model moves added 1.36 points at the median over adapting only tiers and roles, also clearing two points on just one day. The rule required two days for each test. [Daily scores](runs.csv) · [Paired differences](comparison.csv)

The forecast shifted workers between models three times on each recurring day. It used full replicas throughout generation. It split urgent decision work into state encoding and question answering in 259/288 intervals, compared with 73/288 for regular decisions. This is conditional on the simulator's reuse, transfer and batching assumptions. The [physical split](../2026-12-12-l4-disaggregation/report.md) measured a separate second-token penalty that this score does not capture.

## Who benefited?

Counts pool the three recurring days. Each rate divides the joint forecast's wins by the entire 259,200 simulated seconds. These work types have different units and deadlines.

| Service tier | Fixed | Reactive | Joint forecast | Joint wins / offers | Wins/s |
|---|---:|---:|---:|---:|---:|
| Interactive generation | 78.92% | 90.43% | 91.15% | 20,090 / 22,040 | 0.0775 |
| Batch generation | 75.98% | 87.58% | 94.55% | 2,307 / 2,440 | 0.0089 |
| Urgent decisions | 38.35% | 44.50% | 45.92% | 546,620 / 1,190,400 | 2.109 |
| Regular decisions | 53.05% | 48.89% | 51.37% | 567,100 / 1,104,000 | 2.188 |

Batch generation gained the most over reactive planning. The joint forecast delivered 19.07 useful interactive and 13.61 useful batch tokens/s. Urgent decision attainment remained below half. Fixed placement still won on regular decisions. Cold state registrations consumed resources separately. The joint forecast completed 133,520/167,300, compared with 131,480 for reactive and 129,900 for fixed placement. [Per-tier outcomes, rates and worker time](tiers.csv)

## Why the result reversed

At a 30-minute lead, the forecast's absolute error divided by total demand was 5.73% across the four demand-level series, versus 15.75% for persistence. Moving the daily pattern six hours earlier changed those errors to 71.03% and 15.64%. The seasonal forecast kept yesterday's schedule throughout the shifted day. In 65 of 70 intervals with the highest interactive demand, it assigned a single interactive worker. Reactive planning assigned three in 66 and two in four. Interactive attainment fell to **54.68% versus 91.91%**. [Forecast errors by lead and tier](forecast.csv) · [Allocation history](timeline.csv) · [Burst lookup](bursts.csv)

The joint forecast also lost 4.72 points to reactive planning with unpredictable hourly profiles. At 20% longer service times it beat reactive by 0.70 points but lost 3.15 to fixed placement. With six workers its median advantage over reactive was 0.65 points, while both protected tiers fell more than two points behind their stronger control. A global score can hide a local shortage. All comparisons use medians of paired differences.

[Phase 18B](../2026-12-12-simulated-hybrid/report.md) tested a fallback on new days against these controls. The 30-minute rule recovered most of the early-peak loss but missed the interactive delivery criterion.

## Evidence limits

All fleet outcomes are CPU simulations. The workload repeats independent, cold bursts with synthetic daily demand and a fixed correctness mask. It reuses the [Phase 12 calibration](../2026-12-11-simulated-fleet/report.md). The 29 original holdout comparisons reproduced the same six passing validation groups and the same **50.28% median decision p95 error** against a 20% target. The three days are sensitivity examples. They cannot establish production capacity, forecast accuracy or latency guarantees. [Validation](validation.csv)

The replay checked 588,600 burst outcomes across 4,320 combinations and evaluated 210 policy-days. The seven tables and private compressed outcome archive reproduced byte for byte. Eight workers consume 192 modeled worker-hours per day including idle and switching time. At the historical Phase 12 rate this represents $187.70 per day for every eight-worker policy. No GPU or paid service was used.
