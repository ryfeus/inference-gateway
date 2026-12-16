# Phase 5 overload and recovery

Compare six admission policies on one dedicated GPU. Each receives the same fixed, open-loop requests and must account for every offer. Record offers, acceptance, rejection, cancellation, dispatch, first token and completion using a monotonic clock. The service objective requires both a class first-token deadline and a class completion deadline measured from scheduled arrival. Rejections and cancellations earn zero useful requests and tokens.

Keep the Phase 4 model, context, chunk budget, prefix seeds and output lengths. Reset and prime the engine for each trace. All policies use the same native FCFS engine so the client-side admission decision is the experimental variable. Limit each trace to 36 offers and require the engine to drain before proceeding. Retain the full request lifecycle, native pressure counters and GPU utilization. Archive completed trial evidence with checksums. Isolate incomplete traces on restart.

Compare a low-rate baseline, a rising load, a peak and a return to the baseline arrival rate. Report both wall-clock goodput and offered-cohort attainment so late completions remain attributable to their original offers. Measure the time from the rate drop until previously accepted work clears. Quantify work repeated after seeded prefix loss, and distinguish it from internal replay after scheduler preemption.

Use deterministic tests for token reservations, service-class ordering, rejection, queue expiry and recovery accounting. Decide whether collapse occurred from measurements. Run only with the explicitly approved single Oregon host, a private loopback server and the independent termination guard.
