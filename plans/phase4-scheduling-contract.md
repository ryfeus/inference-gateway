# Phase 4 scheduling comparison

Measure first-token and completion latency from scheduled arrival, streamed token gaps, throughput, per-class prefix reuse, fairness and finite-trace starvation for all four roadmap classes. Pair policies by repeat, prompt, warm cache seed and arrival timestamp. Preserve the Phase 3 model, engine, eight sequence slots and 2,048-token budget. Replay its cache-off interference control before extending the context and enabling local prefix reuse.

Record the actual native scheduler settings and the layer at which each policy chooses its next request. Compare native FCFS and priority with an experimental client-side admission queue, including an eight-slot FIFO control. Preserve every arrival, admission, first token, completion and cache counter. Count deadline breaches and long service delays, and state the limits of a finite workload. Calibrate first-token estimates with cold and warm measurements.

Use a fresh cache for each trace, verify output counts and require all classes to drain. A failed trial retains partial diagnostics and is excluded until successfully replayed. Test tie-breaking, overdue requests and trace identity. Use one guarded Oregon host within four hours, archive the results and verify termination.
