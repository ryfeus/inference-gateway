# Phase 18D · A 15-minute trigger can miss an eight-hour shift

**Keep reactive planning as the baseline.** The 0.75 rule passed all six [earlier tests](../2026-12-12-simulated-switching/report.md) on fresh demand days, yet failed the response test for **all six smaller persistent changes**. Only the interactive decrease passed the separate delivery test. The most severe miss occurred when interactive demand rose by one level for four hours.

[Main findings](../README.md) · [Frozen criteria](../../plans/phase18d-persistent.md) · [Replay](../../docs/phase18d-persistent.md) · [Verdicts](verdicts.csv) · [Hashes](provenance.json)

## What one extra level cost

From 01:00 to 05:00 the usual interactive load is one level, or four pairs of requests per burst. Adding one level doubles that typical load. The change is small on the four-tier error scale but substantial for this tier.

The 0.75 planner assigned a single interactive worker in **524 of 640** affected intervals, versus 33 with reactive planning. It delivered **59,440 of 157,800** interactive offers on time (37.67%). Reactive delivered **148,210** (93.92%). The fixed layout kept two interactive workers throughout and delivered 97.56%. These are pooled observations across simulated bursts and three orderings.

Only four of 40 days entered fallback within 30 minutes. One also entered on the matched day without the shift, leaving **three attributable early responses**. On 23 days the planner never entered during the shift. No day stayed reactive for the required 75% of the window. Across all days it spent just 8.13% of the affected time in fallback.

![Response days at 0.75 and 0.50 for six shifts and a threshold control, alongside the share of interactive requests meeting both deadlines after a one-level rise.](persistent.png)

## The error has no memory across intervals

The planner compares forecast and offered levels in each of four tiers every 15 minutes. It sums the four absolute differences and divides by four. One missed level gives 0.25, two give 0.50 and three give 0.75. The rule enters reactive mode at 0.75. Two consecutive readings at or below 0.25 restore forecasting.

With perfect history and no noise, 32 consecutive observations at 0.25 or 0.50 produced **zero entries**. At 0.75 the rule switched on the first decision after the change. With noise, occasional errors can push an otherwise small miss over the threshold. A persistent one-level miss also satisfies the recovery threshold, so the rule can switch back while that miss continues.

## Four-hour results for the 0.75 rule

| Demand change | Early entries after pairing | Full responses | Window score vs reactive | Interactive delivery vs reactive | Urgent delivery vs reactive | Service |
|---|---:|---:|---:|---:|---:|---|
| Interactive +1 | 3 | 0 | −15.00 | −56.25 | +0.08 | Fail |
| Urgent +1 | 3 | 0 | +0.16 | −1.26 | −4.20 | Fail |
| Interactive −1 | 2 | 0 | +1.43 | +6.81 | −0.96 | Pass |
| Interactive +2 | 20 | 20 | −1.51 | −12.33 | 0.00 | Fail |
| Interactive +1, urgent +1 | 19 | 19 | −2.13 | −12.14 | −0.03 | Fail |
| Interactive +1, batch −1 | 19 | 19 | −2.95 | −11.23 | 0.00 | Fail |
| Threshold control, interactive +2 and urgent +1 | 39 | 39 | 0.00 | −0.49 | 0.00 | Pass |

Each count is out of 40 days. The last row is a separate control. The decrease started at 07:00, all other changes at 01:00. Differences are percentage points. Weighted score differences are paired daily medians over just the affected intervals. Tier differences pool successful offers over all offers. A generation must meet both deadlines and a decision must be correct and on time. All failed offers remain in the denominator.

- **Response** requires 30 days with a new entry within 30 minutes, no coincident early entry in the matched unshifted plan, reactive coverage of at least 75% including the last interval, and a return within 60 minutes. Days already in fallback at onset receive no credit.
- **Service** requires 30 days within one weighted score point of reactive or better, and pooled interactive and urgent delivery each within two points or better. The urgent increase illustrates why both matter. Its overall score gained 0.16 points while urgent delivery fell from 47.46% to 43.26%.

A daily score can hide the loss. For interactive +2, the median advantage over reactive was **+0.60 points across the day** and **−1.51 during the change**. Conversely the interactive decrease met the service criteria despite zero full responses.

## Does waiting longer help?

In separate trials starting at 15:00, all three durations shared the same initial observations. A one-level increase got three paired early entries. Extending the change from one to four to eight hours raised the fraction of time reactive from 7.5% to 15.3% to 18.9%. **No duration met the full response test on any day.** The eight-hour interactive deficit was 18.49 points. With two extra levels, eight-hour coverage reached 90.7% and delivery passed, but only 19 days met the full response criterion. The eight-hour traces end one hour before midnight. An exit exactly at midnight falls outside the recorded decisions.

## Alternatives and limits

At 0.50, the 15-minute planner passed three of six response tests and four service tests. Interactive +1 still delivered only 74.83% on time. It entered fallback 216 times on recurring days, exceeding the switching limits. The 0.75 rule entered only 17 times, stayed within two entries on all 40 recurring days and spent 1.04% of recurring time in fallback. It also passed the six-hour early peak, unpredictable demand and temporary recovery checks. None of the tested hybrids met the full adoption criteria.

The next useful comparison is a sustained, same-direction error check per tier alongside the existing large-shift trigger. Test whether it catches small increases without giving up the recurring-day limits. That rule has not been evaluated here.

The CPU replay used 40 fresh synthetic seeds, 17 scenarios, six policies and the three existing service orderings. We verified 8,640 original control intervals and independently reconstructed 4,080 daily scores and 3,120 affected-window scores from service cells. Two replays matched byte for byte. The simulator uses independent cold bursts, coarse demand levels and a [50.28% median decision p95 error](../2026-12-12-simulated-planning/validation.csv). These rates cannot establish live capacity. No GPU resources or live services were used.

[All comparisons](summary.csv) · [Paired transitions](events.csv) · [Daily scores](days.csv) · [Tier counts](tiers.csv)
