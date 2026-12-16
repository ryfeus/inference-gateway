# Phase 18D · Small persistent demand shifts

Test the unchanged [Phase 18C](phase18c-switching.md) 15-minute rule at 0.75. A single interval needs three total levels of absolute forecast error across the four pools. A smaller persistent change may never trigger fallback without noise. Test both response and service, because a missed alarm need not cost useful responses. Freeze the [cases and seeds](../experiments/persistent.json) before scoring. Use local CPU only, up to one CPU hour and 500 MiB of private output. No infrastructure or deployment.

## Matched demand

Use 40 new seeds disjoint from all earlier planning phases. Retain the historical three days, fourth scored day, 15% perturbations, fleet and calibration. For each seed apply an exact constant integer offset to the recurring day's realized levels after noise, only inside the given half-open interval. Reject out-of-range results instead of clipping them. Preserve all other observations, including prior history. The planner sees only completed intervals.

- Primary changes last four hours. At 01:00 test +1 interactive, +1 urgent, +2 interactive, +1 each in interactive and urgent, and +1 interactive with −1 batch. At 07:00 test −1 interactive. Pool levels have different offer counts.
- At 01:00 include a threshold control of +2 interactive and +1 urgent. Separately compare one, four and eight hours beginning at 15:00 for +1 and +2 interactive. Keep duration checks outside the primary tests. Test exact 0.25, 0.50 and 0.75 errors without noise with deterministic fixtures.
- Compare static, seasonal, always-reactive, 30-minute, 15-minute at 0.50 and the candidate. Preserve the four Phase 18C control scenarios and both switching limits on recurring days. Do not retune the rule.

## Predeclared tests

Evaluate each primary change separately. Average the three existing service orderings within each seed. Use median paired differences. Keep full-day and affected-window outcomes separate. Retain all offers, cold registration work, both generation deadlines and decision correctness. Carry worker state across the whole day. No resets at the intervention.

1. **Response** requires at least 30 of 40 days to meet all conditions together. Start outside fallback and enter within the first two decisions after onset. Exclude credit if the matched unshifted plan also enters during those two decisions. Stay reactive for at least 75% of the affected intervals including the last one. Return within four intervals after normal demand resumes. Report raw detections, coincident entries, time in fallback and misses separately. The first changed observation can influence only the next decision.
2. **Service** requires an affected-window weighted score within one point of reactive or better on at least 30 of 40 days, and pooled interactive and urgent delivery each within two percentage points of reactive or better in that window. Report the corresponding comparison with seasonal. Small changes may leave the original layout adequate, so the earlier two-point improvement over seasonal applies to the original large-shift and unpredictable controls only.
3. **Controls** repeat all six Phase 18C requirements on the new seeds. Report control failures independently. Require both primary tests on all six changes and the original controls for adoption.

Check prior hashes and original control assignments, pairing, forecast causality, complete supply and deterministic replay. Retain the [Phase 12 validation error](../results/2026-12-12-simulated-planning/validation.csv). Fresh synthetic days reuse previously simulated cold bursts. They do not provide live service guarantees.
