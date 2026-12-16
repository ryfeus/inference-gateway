# Lab 06 · Find where the simulator fails

[Course](../README.md) · [Previous](05-contracts.md) · [Next](07-placement.md)

**Can you trust a predicted 95th percentile (p95) latency?** A simulator estimates service times and queue order. At simultaneous releases, multiple legal admission orders can give very different tails. A forecast has to choose an order before observing the run.

The table compares forecasts against measured L4 trials. Each trial contributes one absolute percentage error for its p95. Compare the median of those errors for shifted releases (`holdout`) and tied arrivals (`tie`).

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-11-l4-decision-tail/validation.csv") as f:
    for r in csv.DictReader(f):
        if r["step"] == "calibrated" and r["condition"] in {"holdout", "tie"}:
            print(r["condition"], r["repeats"], "trials",
                  f"{float(r['median_p95_ape']):.2f}%")
PY
```

### Expected output

```text
holdout 12 trials 7.04%
tie 6 trials 53.63%
```

A 20% median-error target gives two different verdicts. In a full queue, admitting a slow question just before a long registration can change which request defines p95. Averages across both release patterns hide this sensitivity.

![Prediction errors by admission and batching control](../results/2026-12-11-l4-decision-tail/decision-tail.png)

## Your turn

Change `calibrated` to `observed_order`. How does the tie error change? Would you use this number to predict a future deployment?

<details>
<summary>Check your answer</summary>

The median falls to 6.45%. That calculation uses admission order observed after release. It helps diagnose the error. It cannot supply the missing order at forecast time.

</details>

## Go further

[Replay the Phase 13 tables locally](../docs/phase13-decision-tail.md#portable-replay). For a longer project, run Phase 12 and the Phase 18 sequence on CPU. Keep the same seeds and worker counts across policies. Score the shifted peak separately and check both trigger frequency and delivery. Only a new timing capture needs [one L4](../docs/live.md) and `make live-phase13`.

- **12 · Simulation** · [Placement across simulated workers](../results/2026-12-11-simulated-fleet/report.md) · [Procedure](../docs/phase12-simulation.md)
- **13 · 1 L4** · [Errors in decision latency forecasts](../results/2026-12-11-l4-decision-tail/report.md) · [Procedure](../docs/phase13-decision-tail.md)
- **18 · Simulation** · [When to move a worker](../results/2026-12-12-simulated-planning/report.md) · [Procedure](../docs/phase18-fleet-planning.md)
- **18B · Simulation** · [Switching to reactive planning](../results/2026-12-12-simulated-hybrid/report.md) · [Procedure](../docs/phase18b-hybrid.md)
- **18C · Simulation** · [Limiting unnecessary switches](../results/2026-12-12-simulated-switching/report.md) · [Procedure](../docs/phase18c-switching.md)
- **18D · Simulation** · [Detecting sustained shifts](../results/2026-12-12-simulated-persistent/report.md) · [Procedure](../docs/phase18d-persistent.md)
- **18E · Simulation** · [Forecast errors by tier](../results/2026-12-14-simulated-tier-errors/report.md) · [Procedure](../docs/phase18e-tier-errors.md)
