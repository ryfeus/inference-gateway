# Phase 18C · Does 15-minute fallback switch too often?

Freeze the [test configuration](../experiments/switching.json) before replay. The primary candidate is the unchanged [Phase 18B](phase18b-hybrid.md) fast rule. Test whether it passes the same service and recovery tests while keeping unnecessary changes rare. Local CPU budget of one hour and 500 MiB of private files. No providers, paid infrastructure or deployment.

## What counts as an unnecessary switch

Use the recurring scenario with its original 15% perturbation probability and no injected shift. Count **every transition from seasonal to reactive** on these days as a false entry, even when the response happens to improve service. Return transitions, consecutive intervals already reactive and model moves are separate. A day starts seasonal with an empty detector. The last observation cannot trigger a scored decision past midnight.

- At least **36 of 40** recurring days must have **at most two entries** each. This allows two short interventions on a typical day and exceptions on at most 10% of days.
- Across all 3,840 recurring intervals, **at most 5%** may be reactive. Two episodes require a minimum of four intervals to clear when both complete, about an hour. The second limit allows some longer episodes and prevents passing by staying reactive.
- Both limits are inclusive. Also report all entries and exits, model moves, unavailable hours and time in fallback. The entry count is a proxy for avoidable interventions under the synthetic stable regime. Never feed scenario labels or the true disruption window to a planner.

## Service and response

Use 40 fresh seeds disjoint from Phases 18 and 18B. Cross every day with the same three held-out service orderings. Use the mean over orderings per seed and median paired score differences. Keep the eight-worker budget, interval weights, movement delay, per-tier deadlines, cold work and denominators. Check previous hashes, demand pairing, complete schedules, pending moves and replay determinism.

Retain all [Phase 18B criteria](phase18b-hybrid.md) with the same 75% day requirement, now 30 of 40. On recurring demand retain seasonal score within one point or better. Separately on the early peak and random hourly profiles retain reactive within one and beat seasonal by at least two on the same days. In each scenario protect pooled interactive and urgent attainment within two points of its retention control or better. On the 06:00–10:00 disruption require new detection within 30 minutes and return within 60 minutes of the end on the same days. Keep pre-existing fallback and missing transitions as failures under the original event definition. Passing requires all four original tests and both switching limits.

## Comparisons

Use frozen static, reactive, seasonal and 30-minute controls. The primary rule uses the last completed interval's mean absolute error over four offered levels. Enter at 0.50 and exit after two consecutive errors at or below 0.25. Test two separate diagnostics using that same 15-minute window and recovery rule.

1. **Capped** permits only the first two entries of any kind in a day. It never forces a premature exit. Count further suppressed episodes using a shadow detector. It cannot know whether an event is genuine.
2. **Selective** raises the entry threshold to 0.75, requiring three total level errors instead of two across four pools. No hard cap.

Preserve all original stress cases. Repeat the four-hour disruption at 02:00, 12:00 and 18:00 to expose early exhaustion of the cap. Report these separately. Do not promote a diagnostic to the primary candidate after scoring. These are synthetic demand traces with independent cold bursts and reused simulated service costs. Preserve the Phase 12 decision tail limitation.
