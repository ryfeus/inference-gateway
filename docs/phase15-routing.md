# Phase 15 · Placement and cache pressure

[Two-L4 results](../results/2026-12-12-l4-routing/report.md) · [Design and decision criteria](../plans/phase15-routing.md) · [Local pilot](../results/2026-12-12-routing-pilot/report.md) · [Client](../benchmarks/route_trial.py) · [Dispatch rules and workload](../benchmarks/route_cases.py) · [Reducer](../benchmarks/route_report.py)

## Reproduce the CPU pilot

From the repository root, use Python 3.12 and uv. No AWS credentials, model weights or live workers are required.

```bash
uv run --frozen python benchmarks/route_pilot.py .lab/phase15/pilot
diff -u results/2026-12-12-routing-pilot/pilot-routing.csv .lab/phase15/pilot/pilot-routing.csv
diff -u results/2026-12-12-routing-pilot/pilot-sweeps.csv .lab/phase15/pilot/pilot-sweeps.csv
diff -u results/2026-12-12-routing-pilot/pilot.json .lab/phase15/pilot/pilot.json
```

The simulation computes virtual arrival and finish times in milliseconds. It processes worker completions before releases at equal times. Each worker has a finite whole-record LRU cache. A queued request can observe changes to residency when it reaches service. The router estimates service at release from its latest record of completed requests. It subtracts elapsed service from the current job and adds estimated costs for queued work. It does not look ahead to actual finish times. The cost of a miss comes from the earlier single-GPU measurements. All labels in this pilot are assumed correct. A win counts one on-time completion.

## Paired live run

The live trial needs explicit approval of region, count, instance type and duration. Verify the AWS profile and follow the [paired setup and cleanup procedure](phase14-disaggregation.md#live-procedure). Inspect the plan on an idle lab, use the two-worker provisioning command only once, and substitute the following for the Phase 14 invocation.

```bash
make live-phase15
```

The order is `probe-0 tight-0 spare-0 tight-1 spare-1 probe-1 spare-2 probe-2 tight-2`. The existing four-hour cutoffs and 207-minute collection deadline stay in force. Under an interrupted client session resume collection of both original SSM invocations. If the benchmark itself failed, retain the full diagnostics and pass only the unfinished cell names to `scripts/lab live-phase15` on the same pair, within the remaining budget. Verify the private source snapshots and both worker manifests. Run `scripts/lab teardown` promptly and confirm the terminations, volumes, temporary security group and schedules as in the paired procedure. Store raw traces and launch logs only under `.lab/`.

To rebuild the tables, set `RUN` to the restored directory name under `.lab/`. Supply any additional directories with scored cells as separate arguments. The reducer verifies a complete matrix before writing tables.

```bash
uv run --frozen python benchmarks/route_report.py .lab/phase15/tables ".lab/$RUN"
gzip -cd results/2026-12-12-l4-routing/offers.csv.gz | cmp - .lab/phase15/tables/offers.csv
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/route_figure.py .lab/phase15/tables
```

### How to read a live replay

- **Probes.** Each probe has a preceding request only on the warm host, unless both are idle. Release the two copies 10 ms after scheduling that blocker. Record the decisions before either result returns. The 72 paired examples have three policy rows each. Use the elapsed time from planned release. Regret is the chosen option's latency minus the faster observed latency. On the independent hotspot replay, only one host receives each offer. Compare the 96 offers per repeat for each router through final drain.
- **Residency.** Seed two different sets of 16 records. A 64-token vLLM block stores 9 MiB at 144 KiB per token. The tight setting has 258 blocks, the spare setting 274. One block is reserved by the engine and one contains the most recent 32-token suffix. Check observed cache settings. Count block lifetime events, subtract suffix recycling and reconcile the remaining full blocks against committed prefix capacity. The client uses a whole-record approximation. Engine counters are authoritative for partial hits.
- **Access patterns.** In the cyclic trace, each host is visited in priming order. In the shuffled trace, each sweep uses an independently seeded permutation for each host. Both have the same releases. The trigger is outside the 256 regular offers. The full-trace clock includes the trigger, baseline, load and slower recovery sweeps. Group records include seeding time separately.
- **Controls.** Fewest outstanding breaks ties toward the original owner. Estimated remaining time compares residual, queued and new service in milliseconds. The guard can reject an offer when that estimate exceeds its remaining deadline and the selected worker is busy. Count all rejections against delivery. The delay intervention occupies the worker's client FIFO for the corresponding measured cold-call service time without sending a model request.
- **Evidence.** Inspect `probes.csv`, `groups.csv`, `offers.csv`, `sweeps.csv`, `schedules.csv` and `feedback.csv`. Check late completions separately from misses, partial hits, actual computed tokens and block turnover. Compare recovery sweeps and per-repeat ranges. The two sample orders test sensitivity to locality. No production routing or retry behavior changes.

The live logger ended before the final 32-token step on each host in each cell. The reducer reconstructs the expected chunks in execution order from per-request usage, checks the independent per-group counters, and compares every logged iteration. It records the outstanding difference in `schedules.csv`. A reordered step, unexplained gap or larger shortfall fails verification.
