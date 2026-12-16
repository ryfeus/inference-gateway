# Phase 21 · Reproduce gateway overhead and delivery

[Measured results](../results/2026-12-14-l4-gateway-overhead/report.md) · [Archive and teardown record](../results/2026-12-14-l4-gateway-overhead/provenance.json)

[Registered design](../plans/phase21-gateway-overhead.md#frozen-trial) · [Synthetic inputs](../benchmarks/overhead_cases.py) · [Loopback adapter](../benchmarks/overhead_proxy.py) · [Driver](../benchmarks/overhead_trial.py) · [Audit](../benchmarks/overhead_report.py)

## First run the fixed control

Run `make check` and `make verify` from the repository root. For the isolated gateway checks use `uv run --frozen python -m pytest tests/unit/test_overhead.py`. The CPU benchmark starts two loopback Uvicorn processes for the fixed SSE responses and a third for the gateway. Use a new output directory. Create no AWS resources for this step.

```bash
uv run --frozen python benchmarks/overhead_trial.py .lab/21/fixed-replay
uv run --frozen python benchmarks/overhead_report.py .lab/21/fixed-tables .lab/21/fixed-replay
```

The responders sleep for 12 ms before eight-token matched streams and 80 ms before the longer bursts and cancellation probes. They pace successive tokens with 1 ms or 5 ms sleeps. Scheduling and I/O affect actual delivery. The warm and cold labels select matched inputs and gateway index state in this control. There is no model cache in the fixed responder.

The benchmark uses the lab's streaming `Forward` and admission `Gate` with a separate private adapter on loopback. It accepts registered synthetic request IDs and two preconfigured origins. Do not expose the adapter or its preparation and trace routes to other callers. Only this single-scope experiment enables the engine prefix caches. The shared gateway's routes, state handles, ownership and no-retry behavior stay unchanged.

## Approved paired trial

Follow the [shared protocol](live.md) and [two-worker procedure](phase14-disaggregation.md#live-procedure). Verify a fresh profile, review `scripts/lab plan-pair`, obtain run-specific approval and provision with `scripts/lab provision-pair`. Check both root volumes and independent cutoffs before `make live-phase21`. The runner launches `overhead-0`, `overhead-1` and `overhead-2`. Each contains 30 matched groups, five open-loop groups and five disconnect groups. Both hosts use the same model, image, eight sequence slots, 2,048-token iteration budget and fixed KV capacity. The first host runs the gateway and client as separate processes.

Keep the private invocations in `.lab/`. After a local interruption set `RUN` to the original run directory name and resume each collector. Leave the running shell wrapper intact.

```bash
python3 scripts/run_live.py --resume ".lab/$RUN/trial"
python3 scripts/run_live.py --resume ".lab/$RUN/peer"
```

Retain failed runs. If a remote repeat failed, run only the missing repeat names with `scripts/lab live-phase21` on this pair within the original budget. Verify source and both worker inventories. Use `scripts/lab teardown` promptly and confirm both terminations, volume removal and removal of the temporary group, policies and schedules. Retain private archives.

## Analyze both environments

Use the original fixed and paired captures with the matching source. Pass extra recovery run directories at the end if necessary. The replay above produces a new set of local timings.

```bash
uv run --frozen python benchmarks/overhead_report.py .lab/21/tables .lab/21/fixed-replay ".lab/$RUN"
MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/overhead_figure.py .lab/21/tables
```

- `requests.csv` gives each original offer, selected worker, dispatch lag, deadlines and outcome. Latency values are milliseconds from scheduled release. Time to disposition includes refusals. Successful completion times require usage, output length and end framing.
- `pairs.csv` subtracts the direct path and each preceding path for the same repeat, input condition, width and ID. The prior path is the preceding feature in the fixed ladder, independent of execution order. Each direct pair appears once. The post-run rank columns count one plus the number of earlier first tokens received on that replica within that wave. Ties share a rank. The reducer checks admission, destination and cache exposure before computing any deltas.
- `added.csv` gives median, p95 and p99 of signed differences. Each pooled row uses 144 pairs. Use the individual repeats to check the ±5 ms criterion. Agreement compares generated token IDs. Fixed outputs are deterministic. Greedy live results can vary with scheduling.
- `gateway.csv` reports process CPU from first ingress through final close divided by all offers, total gate wait including timeouts, and timing distributions for forwarded requests. Preparation covers ingress to queue and acquisition to upstream submission. The backend leg includes request construction, transport and the wait to first nonempty response bytes. Cleanup is measured from the client's stream close to release of the gateway request on one host's monotonic clock. Negative differences mean the relay closed before the client finished its local close operation.
- `delivery.csv` reports per-class and aggregate service through final drain. Active includes every arrival. The dedicated cancellation trials are separate. For a full group select `kind=all` once. Pooled rates use summed elapsed seconds.
- `workers.csv` separates measured work, priming, rejected and abandoned work. Prime time is for the pair and appears on both worker rows. `schedules.csv` checks measured scheduler work, direct and forwarded warm-ups, and the terminal probe against engine counters. The worker column `abort_extra` counts scheduled decode positions beyond the generation counter on disconnected requests. The schedule column `probe_missing` isolates unlogged positions of the unscored final probe.
