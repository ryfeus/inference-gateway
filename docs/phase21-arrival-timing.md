# Phase 21 · Reproduce the local arrival timing experiment

[Results](../results/2026-12-14-cpu-arrival-timing/report.md) · [Frozen design](../plans/phase21-arrival-timing.md) · [Capture](../benchmarks/arrival_trial.py) · [Reduction](../benchmarks/arrival_report.py) · [Original live replay](phase21-gateway-overhead.md)

Use Python 3.12 and a quiet local host. No provider or model is required. The capture uses ephemeral loopback sockets. Give it a fresh directory. It creates a relay and two responders in separate child processes for each repeat and shuts them down on exit.

```bash
root=.lab/phase21-arrivals
uv run --frozen python -m pytest tests/unit/test_arrival_timing.py
uv run --frozen python benchmarks/arrival_trial.py "$root/capture"
for out in tables replay; do
    uv run --frozen python benchmarks/arrival_report.py "$root/capture" "$root/$out" || exit 1
    MPLBACKEND=Agg uv run --frozen --extra trial python benchmarks/arrival_figure.py "$root/$out" || exit 1
done
diff -r "$root/tables" "$root/replay"
```

A fresh capture measures new wall times. To reproduce published values use the matching private capture listed in [provenance](../results/2026-12-14-cpu-arrival-timing/provenance.json). The two reductions above must agree on the same host and inputs. Reuse the recorded Python and library versions for comparison. Fonts may change the rendered PNG.

## Reading the tables

- Join `pairs.csv` on repeat, block, span and sequence. The same sequence within a block uses the same body and host across spans. Offsets in milliseconds are drawn once per block and scaled to each span. The relay registry resets between waves. `first` gives the path run first in that block and span.
- Each latency is in milliseconds. `lag` measures scheduled release to client launch. `outbound` measures launch to first entry at the assigned responder. `responder` ends at the first outgoing body. `inbound` ends when the client sees token one. Within each pair, the four signed differences sum to `ttft`. To reproduce the simultaneous tail breakdown, select span zero, sort descending by `ttft`, take the first 173 rows and average each column.
- In `added.csv`, use `rep=pooled` for all 144 matched waves per span. The [original rule](../plans/phase21-gateway-overhead.md#decision-and-audit) requires a percentile within ±5 ms when pooled and in at least two repeats. The separate halving test compares just the zero and 100 ms spans. The reducer uses unrounded values.
- `waves.csv` has one row per path per wave. Peak counts in-flight client streams from actual launch through close. Tied closes precede launches. Seconds run from the first scheduled arrival to the last client, relay or responder close. Setup, warm-up, observation reads and pauses between waves are excluded.
- In `delivery.csv`, filter by path, span and repeat. Use `kind=all` once or inspect the four class rows. Counts include all measured offers. The fixed response is checked for framing, usage and token identity. Any missing, duplicate, misrouted or incomplete request invalidates the capture. The original [live admission experiment](../results/2026-12-14-l4-gateway-overhead/report.md) retains refusal and timeout denominators separately.
