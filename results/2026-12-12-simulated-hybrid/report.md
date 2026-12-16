# Phase 18B · When should a planner stop trusting the forecast?

**Keep reactive planning as the baseline.** The hybrid gained 0.94 weighted score points over reactive planning on recurring demand. When demand shifted six hours early, it recovered 9.20 points over the seasonal forecast and finished just 0.33 points behind reactive. But the first half hour cost **2.40 percentage points of on-time interactive delivery** over the whole day. The predeclared limit was two points.

[Main findings](../README.md) · [Test criteria](../../plans/phase18b-hybrid.md) · [CPU replay](../../docs/phase18b-hybrid.md) · [Hashes](provenance.json)

## What changed

The [Phase 18 planner](../2026-12-12-simulated-planning/report.md) assigns eight simulated L4s to two models and four service tiers every 15 minutes. It can start one model move per interval. That worker stays offline for 30 minutes. Both forecast and reactive policies optimize the next hour. The forecast uses the median demand for the same time over three prior days. Reactive planning repeats the most recent demand.

The hybrid starts each day forecasting. After each interval it compares the forecast with **offered demand** on a 1–4 scale across all four tiers. Once two intervals are available, a mean absolute error of 0.50 levels or more triggers reactive planning at the next decision. It keeps measuring the seasonal forecast. Two consecutive windows at or below 0.25 restore forecasting. Pending moves still arrive on schedule.

## Did the hybrid pass?

| Demand | Fixed | Reactive | Seasonal | Hybrid | Hybrid vs reactive | Hybrid vs seasonal | Days meeting score criteria | Overall |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Recurring | 72.34 | 74.30 | 75.20 | 75.22 | +0.94 | 0.00 | 12/12 | Pass |
| Six hours early | 72.38 | 74.34 | 64.71 | 74.18 | −0.33 | +9.20 | 12/12 | **Fail on interactive** |
| Random hourly profiles | 72.63 | 72.20 | 67.55 | 72.14 | −0.16 | +4.62 | 11/12 | Pass |

Scores are medians across 12 new synthetic days per scenario. Differences are medians of paired day differences, so subtracting the displayed medians can give a different number. Each day averages the same three held-out service orderings. The weighted score averages intervals equally and gives interactive generation and urgent decisions twice the weight of batch and regular work. Generation must meet both deadlines. Decisions must be correct and on time. Rejections, withdrawals and timeouts remain in the denominator.

At least nine days had to finish within one point of seasonal or better on recurring demand. For each disruption, at least nine days had to finish within one point of reactive or better **and** beat seasonal by two points. Interactive and urgent attainment, pooled by offer, each had to stay within two points of the corresponding control.

On the early peak, the hybrid delivered **235,185 of 263,160** interactive requests on time (89.37%). Reactive delivered **241,505** (91.77%). Urgent attainment was nearly unchanged at 44.80% versus 44.86%. The hybrid lost 2,300 interactive successes in minutes 0–15 and 4,020 in minutes 15–30. It matched the reactive count in every subsequent interval. The first full error window arrived too late.

![On the early peak, interactive attainment caught up in the third interval. During a four-hour shift every day switched to reactive by 06:30 and returned to forecasting at 10:45.](hybrid.png)

## How quickly did it switch back?

In a separate four-hour disruption starting at 06:00, the detector already had prior observations. Eleven days switched at 06:15 and one at 06:30. All returned at 10:45, 45 minutes after normal demand resumed. **12/12 passed** the joint detection and recovery test. The hybrid gained a median 0.60 points over reactive and 0.28 over seasonal.

The 15-minute spike ended before the planner could act. On 11 days the hybrid entered fallback just as demand returned to normal. The remaining day was already reactive. On a 30-minute spike it caught the second interval on 11 days. Relative to seasonal, the respective full-day differences were −0.12 and +0.04 points.

| Hybrid operation | Time in reactive mode | Median model moves/day | Median unavailable worker-hours/day |
|---|---:|---:|---:|
| Recurring | 2.34% | 3 | 1.5 |
| Six hours early | 97.92% | 8 | 4 |
| Random hourly profiles | 86.72% | 14 | 7 |
| Four-hour disruption | 20.49% | 7 | 3.5 |

Mode changes only select the demand estimate. They do not necessarily move workers. On recurring demand, always-reactive planning needed a median 6.5 model moves per day.

## Would a faster trigger help?

| Error rule | Fallback entries on recurring days | Recurring score vs reactive | Early peak interactive delivery vs reactive | Timely detection and return |
|---|---:|---:|---:|---:|
| 15 minutes | 59 | +0.75 | −0.87 | 12/12 |
| **30 minutes, primary** | **9** | **+0.94** | **−2.40** | **12/12** |
| 60 minutes | 1 | +1.02 | −5.70 | 1/12 |
| 30 minutes, one threshold | 9 | +0.90 | −2.40 | 12/12 |

The 15-minute diagnostic cleared all four tests, but entered fallback on every recurring day. The primary rule did so on five days. Removing the lower recovery threshold increased fallback entries on random profiles from 51 to 68 without improving the early peak. [Phase 18C](../2026-12-12-simulated-switching/report.md) tested this exploratory result on fresh traces. The 15-minute rule passed the original four tests but exceeded both limits on unnecessary switching.

## Where the detector cannot help

Demand error does not detect a slower engine. Increasing service time by 20% left the hybrid's mode decisions unchanged and put it 3.50 score points behind fixed placement. Relative to reactive, the hybrid lost 0.33 points for a three-hour late peak. With a six-hour early peak it lost 0.05 with six workers, 0.33 with a 45-minute switch and 0.32 with arrival jitter. These stress cases did not determine the pass criteria.

This CPU simulation used independent cold bursts, free role changes between drained bursts and a fixed decision correctness mask. The [original validation](../2026-12-12-simulated-planning/validation.csv) still has 50.28% median decision p95 error. The early peak starts at a day boundary with an empty detector. A running fleet may have recent observations, queues and cache state. The experiment establishes neither live latency nor production safety.

The replay matched all 8,640 original control intervals. Two local runs reproduced the 924 daily schedules, four CSVs, compressed decision archive and figure byte for byte. No paid workers or live changes.

[Paired summaries](summary.csv) · [Daily scores and transitions](days.csv) · [Pooled tier counts](tiers.csv) · [Interactive outcomes by interval](profiles.csv)
