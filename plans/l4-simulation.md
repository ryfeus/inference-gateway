# L4 simulation update

This is an exploratory CPU analysis after [Phase 22](phase22-validation.md). The results were known during development. Keep the original commands, input files, measured outcomes and gates reproducible.

## Scope and boundaries

- Provide an opt-in one-replica profile for four or eight simultaneous routing and interactive pairs spaced one second apart. Distinguish a reset from immediate replay of the same prompts. Estimate timing from the first pair and whole-burst drain. Keep the event queue, token counts, memory budget and both deadlines. Never fit win counts.
- Hold out an entire host and its order at a time. Fit on the other two hosts across both loads. Update planner training on the independent Phase 18 training orders. Score the two measured cells with the excluded host's outcomes, keeping the other cells simulated. Keep the original demand histories, policies, weights and adoption criteria.
- Use idle, locally staged moves in each direction. Charge the event clock and placement estimate consistently. For interval planning round the slower training maximum up to whole intervals. Exclude staging.
- Stress the scheduled decision forecast with intact Phase 13 admission delays, preserving deadlines relative to scheduled release. Reuse only isolated Phase 22 probes for local costs. Keep target admission times and outcomes out of the forecast. Compare nearest-rank p95 against the previous scheduled predictor, including worst errors. Treat the delay samples as scenarios, without a coverage guarantee.

## Verification and limits

Reject duplicate, missing, mismatched or invalid calibration inputs. Check deterministic replays, isolation of folds and profile state, capacity and deadline accounting, and historical controls. Report per-class results even if aggregate error is small. Compare against the original ten-point attainment and 20% decision p95 tolerances.

No serving, persistence, identity, network or infrastructure changes. No live runs. Only portable synthetic timings belong in source control. Three host orders cannot validate new shapes, independent cache eviction, production traffic or a physical eight-worker fleet. Forwarded latency differences include scheduling reversals and cannot be charged as a fixed cost.
