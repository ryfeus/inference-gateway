# Phase 18E · Two consecutive misses caught the shift but left callers waiting

**Keep reactive planning as the baseline.** In this CPU simulation, checking each tier for two consecutive forecast misses in the same direction passed the response test on **all six** sustained changes. The original 0.75 trigger passed none on the same days. Only **two of six** changes met the service criteria with the new rule, and it exceeded both limits on unnecessary switching.

For a one-level increase in interactive demand, on-time delivery rose from **44.46%** with the 0.75 trigger to **88.47%** with the extra check. Reactive planning delivered **92.77%**. Most of the remaining loss occurred in the 15 minutes while the detector waited for confirmation.

[Trial design](../../plans/phase18e-tier-errors.md#frozen-trial) · [CPU replay](../../docs/phase18e-tier-errors.md) · [Verdicts](verdicts.csv) · [Provenance](provenance.json)

## The cost of waiting for a second observation

Between 01:00 and 05:00, the interactive tier normally receives one level of demand, or four pairs per burst. Adding a level doubles that typical load. With the other three forecasts correct, the mean absolute error is only 0.25. The [previous rule](../2026-12-12-simulated-persistent/report.md) requires 0.75 to switch from the seasonal forecast to the latest observed demand.

The new rule keeps that immediate trigger. After each interval it also records the signed difference between offered and predicted demand for each tier. A match clears that tier's evidence. A reversal starts a new run. Two same-direction misses in any tier trigger fallback, even if the mean error stays low. Recovery takes two consecutive observations at or below 0.25 without either signal. The optimizer carries pending worker moves through every switch.

| Interactive +1, all 40 days and three service orderings | Offers | On time with two misses | On time with reactive | Difference in counts |
|---|---:|---:|---:|---:|
| 01:00–01:15 | 10,080 | 2,770 | 3,300 | −530 |
| 01:15–01:30 | 9,840 | 3,660 | 9,620 | −5,960 |
| 01:30–05:00 | 139,320 | 134,450 | 134,810 | −360 |
| **Entire change** | **159,240** | **140,880** | **147,730** | **−6,850** |

The [post-run breakdown](../../docs/phase18e-tier-errors.md#locate-the-interactive-loss) puts **87% of the deficit in the second interval**. At 01:15, reactive planning could use the first changed observation. It assigned at least two interactive workers on all 40 days. The two-miss policy still assigned just one on 33 days. From 01:30 onward it assigned one in only two of 560 intervals. The fixed layout delivered 96.75% in this particular window.

## Detection and service gave different answers

![Six simulated changes passed the response threshold with per-tier evidence. Four fell below the interactive delivery floor.](tier-errors.png)

Each row below compares 40 paired four-hour changes. The decrease began at 07:00 and all other changes began at 01:00. Coverage is the share of affected intervals in reactive mode. Score differences are median paired percentage points for the affected window. The last two columns show how often the weighted score met its floor and whether the complete service test passed.

| Change | Full responses | Coverage | Score vs reactive | Score vs seasonal | Days within 1 point of reactive or better | Service |
|---|---:|---:|---:|---:|---:|---|
| Interactive +1 | 33 | 88.8% | −1.06 | +15.40 | 10 | Fail |
| Urgent +1 | 33 | 88.4% | 0.00 | −0.26 | 40 | Pass |
| Interactive −1 | 31 | 89.1% | 0.00 | −2.62 | 40 | Pass |
| Interactive +2 | 33 | 90.6% | −0.89 | +12.22 | 38 | Fail |
| Interactive +1, urgent +1 | 33 | 90.9% | −1.06 | +14.94 | 17 | Fail |
| Interactive +1, batch −1 | 33 | 90.6% | −1.48 | +20.19 | 14 | Fail |

**Response** requires at least 30 days with a new entry within 30 minutes, no concurrent early entry on the paired unshifted day, at least 75% coverage including the last interval and return within an hour. For interactive +1, three days started in fallback. Of 37 raw early entries, three coincided with an unshifted entry. All 34 remaining days met the coverage conditions and one returned too late. [Paired events](events.csv)

**Service** requires at least 30 days meeting the weighted score floor. Each protected tier must also deliver within two percentage points of reactive or better, pooled over offers. Interactive +2 met the score floor on 38 days but missed the interactive floor by 1.18 points. The full-day score exceeded reactive by 0.83 points while the affected-window score fell by 0.89. Urgent +1 met both floors, with 46.83% correct on time versus 46.90% for reactive. The floors are relative to the baseline. [Tier counts and rates](tiers.csv) · [Daily scores](days.csv)

## Switching on recurring days

| Policy | Fallback entries | Days with at most two entries | Reactive intervals | Share of recurring time |
|---|---:|---:|---:|---:|
| Immediate 0.50 | 189 | 6 | 420 | 10.94% |
| Immediate 0.75 | 19 | 40 | 44 | 1.15% |
| Immediate 0.75 plus per-tier evidence | 100 | 19 | 225 | 5.86% |
| **Required** | | **At least 36** | **At most 192 of 3,840** | **At most 5%** |

Of 100 entries on unshifted days, 82 came from per-tier evidence alone, 16 from the immediate trigger alone and two from both. The rule recorded 96 exits. Its median day had three model moves and 1.5 worker-hours unavailable, the same medians as the 0.75 rule. A change in the forecast input need not move a worker.

In the separate noon probes, the two-miss rule entered four times on the flat control, four times with isolated spikes and eight times with alternating errors. It spent 12, 12 and 22 of 480 observed decisions in fallback respectively. All four extra entries under alternation reached 0.75 because two other tiers also missed. Each had only one observation in the current interactive direction. The spikes added no entries. These probes preserve other tiers' noise. [Matched alarms](alarms.csv)

## Controls and duration

The new candidate passed the three earlier service controls. It stayed within one point of seasonal on 40/40 recurring days. On the six-hour early peak and unpredictable days it met both score requirements on 40 and 37 days respectively. Median gains over seasonal were 9.03 and 4.06 points. It also passed detection and recovery on 37/40 temporary disruptions starting at 06:00. The separate 02:00, noon and 18:00 shifts yielded 34, 37 and 37 responses.

The threshold control of interactive +2 and urgent +1 passed response on 33 days and met the service test. For increases beginning at 15:00, full responses for **one, four and eight hours** were 2, 35 and 31 days at +1 and 10, 37 and 32 at +2. Waiting two intervals leaves just half of a one-hour change for fallback. Both short cases missed the urgent delivery floor. Both longer durations passed service for both sizes. None of the seven hybrid policies passed the complete adoption rule. [All comparisons](summary.csv)

## Scope and verification

The experiment simulated eight workers, 40 fresh seeds, 23 scenarios, ten policies and three frozen service orderings. Each seed used three days of prior demand and one scored day. The replay retained cold registration work, both generation deadlines, correct on-time decisions and all failed offers. It averaged orderings within a seed before taking paired differences. The unshifted and changed assignments matched through the onset decision.

The first replay attempts stopped when the flat control matched a recurring day's demand. Four recurring days were already flat during that window. We corrected the duplicate check to allow only same-seed recurring and flat matches with different histories. The frozen rules and seeds stayed unchanged. There were 916 distinct scored demand traces and 920 unique history and demand pairs. The first 8,000 plans of each attempt matched the completed runs after accounting for the additional history hash.

Two complete replays reproduced the six CSVs, private decision archive, provenance and figure byte for byte. We checked 8,640 original control intervals and independently reconstructed 9,200 daily scores and 6,400 window scores from the service cells. The simulation uses coarse levels, independent cold bursts and reused service costs. The [original median decision p95 error](../2026-12-12-simulated-planning/validation.csv) was 50.28%. These results do not establish production capacity. No GPU or paid infrastructure was used.
