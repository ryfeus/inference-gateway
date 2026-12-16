# Phase 18C · Can a 15-minute planner ignore noise and still catch a shift?

**The original 15-minute rule failed both switching limits.** It passed all four delivery and recovery tests, but entered fallback 222 times on 40 recurring days. Raising the error threshold from 0.50 to 0.75 cut those entries to 33 and passed all six tests. This higher threshold was a planned comparison. [Phase 18D](../2026-12-12-simulated-persistent/report.md) subsequently found that it missed smaller sustained changes.

[Main findings](../README.md) · [Predeclared criteria](../../plans/phase18c-switching.md) · [CPU replay](../../docs/phase18c-switching.md) · [Verdicts](verdicts.csv) · [Hashes](provenance.json)

## What counted as unnecessary?

On recurring days the demand profile repeated with random perturbations and no injected shift. We counted each entry into reactive mode as unnecessary, including cases where reacting helped. We required **at most two entries on at least 36 of 40 days** and **at most 5% of all recurring intervals in fallback**. The time limit prevents a planner from passing by remaining reactive all day.

| Rule | Entries | Days with ≤2 entries | Time reactive | Median model moves/day | All criteria |
|---|---:|---:|---:|---:|---|
| 15 minutes, original | 222 | 1/40 | 12.99% | 4.5 | Failed both switching limits |
| 15 minutes, hard cap | 80 | 40/40 | 4.74% | 3 | Failed unpredictable demand and recovery |
| **15 minutes, higher threshold** | **33** | **38/40** | **1.85%** | **3** | **Passed** |
| 30 minutes, previous baseline | 34 | 39/40 | 2.47% | 3 | Failed early interactive delivery |

Every 15 minutes, each rule compares the seasonal forecast to offered demand on a four-level scale in each of four tiers. The original reacts to two total levels of absolute error in one interval. The higher threshold requires three. Both return to forecasting after two consecutive errors averaging at most 0.25 per tier. Switching the demand estimate can leave workers in place. A model move still costs 30 minutes of unavailable worker time. On recurring days the original lost a median 2.25 worker-hours per day to moves and the higher threshold lost 1.5.

![The original rule exceeded two entries on 39 days. The higher threshold exceeded two on two days. A hard daily cap missed all 40 evening disruptions.](switching.png)

## Why the hard cap failed

The cap allowed the first two fallback episodes of any kind. By 18:00 all 40 simulated days had already used both. The median second entry was at 07:30 and the latest at 17:00. The capped planner consequently missed every evening shift. On unpredictable hourly profiles it suppressed 113 entries and lost 9.45 points of interactive delivery versus reactive planning.

| Start of four-hour shift | Original | Hard cap | Higher threshold |
|---|---:|---:|---:|
| 02:00 | 35/40 | 33/40 | 38/40 |
| 06:00, primary | 38/40 | 26/40 | 39/40 |
| 12:00 | 36/40 | 10/40 | 38/40 |
| 18:00 | 34/40 | 0/40 | 38/40 |

Each count requires a new entry within 30 minutes, reactive mode in the last disrupted interval and a return to forecasting within an hour. A planner already reactive at onset receives no credit. That explains both misses for the original and the one miss for the higher threshold at 06:00. Every other day in that test triggered after 15 minutes. Only the 06:00 test determined the recovery verdict.

## Did delivery hold up?

| Demand | Original vs reactive | Higher threshold vs reactive | Higher threshold vs seasonal | Original passes | Higher passes |
|---|---:|---:|---:|---:|---:|
| Recurring | +0.79 | +1.13 | 0.00 | 39/40 | 40/40 |
| Six hours early | −0.16 | −0.16 | +8.89 | 40/40 | 40/40 |
| Unpredictable hourly | −0.06 | −0.08 | +4.28 | 39/40 | 39/40 |

Differences are median paired percentage points. For each scenario at least 30 days must retain the reference score within one point or better. The reference is seasonal on recurring days and reactive otherwise. The two disrupted scenarios also require beating seasonal by two points on those same days. Separately, pooled interactive and urgent delivery must each stay within two points of the reference or better.

The early peak was large enough to trigger both 15-minute rules after the first observation on all 40 days. Each delivered **793,235 of 878,880** interactive offers on time (90.26%), versus **801,275** for reactive (91.17%). The 0.91-point loss passed the limit. The 30-minute rule lost 2.57 points.

## Where this evidence stops

Neither rule caught a 15-minute spike before it ended. For a 30-minute spike the higher threshold passed detection and return on 39/40 days versus 35/40 for the original. With a three-hour late peak the higher threshold lost 0.56 score points to reactive. It tied reactive on the six-worker early shift and lost 0.16 points with either arrival jitter or a 45-minute move. When service time increased by 20%, demand errors stayed unchanged. The higher threshold lost 3.45 points to fixed placement. These stress cases are outside the acceptance tests.

This CPU replay used 40 new synthetic demand seeds across 14 scenarios, seven policies and three reused service orderings. Each day averages its orderings before comparison. The [Phase 18 score](../2026-12-12-simulated-planning/report.md) weights interactive and urgent work twice as heavily as batch and regular work. Failed offers stay in the denominator. The simulator has independent cold bursts, a daily detector reset and a [50.28% median decision p95 error](../2026-12-12-simulated-planning/validation.csv). The subsequent persistent-shift trial used synthetic days. Continuous traces remain untested.

All 8,640 historical control intervals matched. Two runs reproduced the four CSVs, archive and figure exactly. An independent reconstruction checked all 11,760 daily scores and pooled offer, success and cold-registration counts. No GPU resources or live services were used.

[All scenarios](summary.csv) · [Per-day evidence](days.csv) · [Tier counts and rates](tiers.csv)
