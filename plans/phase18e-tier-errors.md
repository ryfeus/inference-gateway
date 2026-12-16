# Phase 18E · Persistent forecast errors by tier · P1

**Can the planner catch small sustained changes without reacting to noise?** [Phase 18D](../results/2026-12-12-simulated-persistent/report.md) found that one extra interactive level doubled the usual load in that tier while contributing only 0.25 to mean error. Run independently on CPU.

## Compare on fresh paired days

Keep the immediate 0.75 trigger. Also accumulate signed differences between offered and seasonal demand within each tier after each completed interval. Test consecutive misses in the same direction. Clear that tier’s evidence on a match and restart on reversal. Keep fallback active while the persistent signal holds. Freeze the trigger length and recovery rule before scoring.

Compare with fixed, reactive, seasonal and previous hybrid policies. Use 40 fresh seeds, paired unshifted days and the three frozen service orderings. Retain pending worker moves, cold work, deadlines, duration sweeps and the earlier large-shift controls. Include alternating errors and brief spikes to test false alarms.

## Decision rule

Keep both [18C limits](phase18c-switching.md). At least 36/40 recurring days must have at most two entries and at most 5% of recurring intervals may be reactive. Retain all [18D criteria](phase18d-persistent.md) for detection, coverage, recovery and affected-window service on all six changes. Separate each tier’s delivery from daily scores. Label results simulated and preserve the decision-tail limitation. Follow the [shared protocol](../docs/live.md).

## Frozen trial

December 14, 2026. Hypothesis — two consecutive misses in the same tier and direction can identify a one-level shift within 30 minutes without exceeding the recurring-day switching limits. Freeze [seeds, policies and probes](../experiments/tier-errors.json) before scoring. Allow one CPU hour and 500 MiB of private output. No deployment or live resources.

### Candidate

Start the day seasonal with empty evidence. After each completed 15-minute interval, subtract the seasonal prediction from offered demand independently in each pool. Track the signed sum and length of each uninterrupted run of nonzero errors of the same sign. Clear on a match and restart with the new error on reversal. A single two-level miss counts as one observation.

Use the latest actual demand for the next plan if the four-tier mean absolute error reaches 0.75 or any run reaches two observations. Stay reactive while either signal holds. Exit only after two consecutive completed intervals without either signal and with mean absolute error at or below 0.25. Keep observing the seasonal prediction throughout. Carry the full worker state, including pending moves. Never use scenario labels, future observations or test service costs in a decision.

### Evaluation

- Use seeds 18501–18540, three historical days and a fourth scored day, the original eight-worker optimizer and all three service orderings. Compare with the three basic controls, all four 18B hybrids, capped and selective. Keep the original deadlines, decision correctness, cold work and rejected offers. Check archived hashes, the original control decisions, matched demand, worker supply and deterministic replay.
- Inherit the [18D inputs](../experiments/persistent.json) and [response and service tests](phase18d-persistent.md#predeclared-tests) unchanged. Compare with unshifted plans through the onset decision. Score each four-hour change separately. Require both tests on all six, the three [18C service tests](phase18c-switching.md#service-and-response), temporary recovery and both switching limits for adoption. Keep the threshold case, all six duration sweeps and the 02:00, 12:00 and 18:00 large shifts separate. Do not retune or promote another policy.
- For two false-alarm probes hold interactive demand at its nominal level two from noon to 15:00 on all four days of a matched control. Keep all other noise. On the scored day only, alternate +1 and −1 each slot or inject three one-slot +1 spikes an hour apart. This supplies exact signed errors without clipping. Count entries and active decisions from the first observable decision through the decision after the final observation (slots 49–60 inclusive). Compare entry times with the flat control. Report entries unique to each probe and differences in active time. These diagnostics do not alter adoption criteria.
- Report median paired score differences after averaging orderings per seed, pooled delivery by tier, daily and affected-window results, fallback entries, coverage, recovery and movement costs. Keep the Phase 12 decision-tail error visible. All results are simulated.
