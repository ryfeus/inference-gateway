# Lab 09 · Retest routing under continuous batching

[Course](../README.md) · [Previous](08-recovery.md) · [Next](10-economics.md)

**Will the cache cascade survive concurrent submissions?** In Lab 07 each worker admitted one client request at a time. Continuous batching allows multiple sequences to share a scheduling iteration. Compare the same cyclic order, tight capacity and cold intervention under both schedules.

Use the serial per-repeat groups for the first column and the already pooled batching table for the second. A deadline guard can reject work. A rejection contributes zero wins and stays in the denominator.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-12-l4-routing/groups.csv") as f:
    serial = list(csv.DictReader(f))
with open("results/2026-12-14-l4-batching/routing_pooled.csv") as f:
    batched = list(csv.DictReader(f))

def wins(rows, policy):
    return sum(int(r["wins"]) for r in rows
               if (r["arm"], r["order"], r["shock"], r["policy"])
               == ("tight", "cycle", "cold", policy))

for policy in ("remaining", "guard"):
    print(policy, wins(serial, policy), wins(batched, policy))
PY
```

### Expected output

```text
remaining 229 584
guard 762 762
```

Each number is out of 768. Batching recovered 355 timely responses for the remaining-work policy, yet the clean baseline was 768. The guard stayed ahead under both schedules. Keep this measured effect separate from predictions fit using the same hosts.

![Batching, residency and routing controls](../results/2026-12-14-l4-batching/batching.png)

## Your turn

Replace `cycle` with `shuffle` and inspect the batched column. Does the guard still have an advantage?

<details>
<summary>Check your answer</summary>

The remaining-work policy delivers 746, the guard 743. The intervention interacts with order. There is no basis here for a universal preference for the guard.

</details>

## Go further

Run [the updated simulator](../results/2026-12-14-simulated-l4/report.md#run-it-locally) on CPU. Phase 22 uses **five L4s** for new hardware validation. Phase 23 uses **two L4s** and the [pinned trace](../docs/phase17a-residency.md#prepare-the-paired-inputs). Review their distinct [plans and teardown](../docs/live.md) before launching either experiment.

- **22 · 5 L4s** · [Checking predictions against five hosts](../results/2026-12-14-l4-validation/report.md) · [Procedure](../docs/phase22-validation.md)
- **22 · Simulation** · [Recalibrating the simulator](../results/2026-12-14-simulated-l4/report.md) · [Procedure](../results/2026-12-14-simulated-l4/report.md#run-it-locally)
- **23 · 2 L4s** · [Continuous batching under pressure](../results/2026-12-14-l4-batching/report.md) · [Procedure](../docs/phase23-batching.md)
