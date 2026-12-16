# Lab 03 · Reserve capacity for urgent work

[Course](../README.md) · [Previous](02-memory.md) · [Next](04-context.md)

**If an urgent question arrives during registration, should it wait?** Registration encodes a reusable state. Hot questions can be cheap while a cold registration occupies the worker for seconds. First-in, first-out (FIFO) serves in arrival order. A reserve protects capacity for urgent work.

Lab 02 counted correct answers by a deadline. Apply the same idea across handoff and verification. Select only the `all` rows because urgent and regular rows subdivide those totals.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-11-l4-decision-scheduling/policies.csv") as f:
    rows = [r for r in csv.DictReader(f) if r["kind"] == "all"]
for policy in ("fifo", "priority", "reserve"):
    cases = [r for r in rows if r["policy"] == policy]
    wins = sum(int(r["correct_on_time"]) for r in cases)
    offers = sum(int(r["offered"]) for r in cases)
    print(policy, f"{wins}/{offers}")
PY
```

### Expected output

```text
fifo 263/384
priority 287/384
reserve 313/384
```

Reserves improved delivery by 50 decisions relative to FIFO. The Phase 8.6 registration control shows the cost. Only 16 of 28 cold registrations were accepted under reserves, down from 26 with FIFO. Keep the registration workload visible when optimizing for existing users.

## Your turn

Print `workload` and `correct_on_time` for each entry in `cases`. Which workload contributes more to the improvement over FIFO?

<details>
<summary>Check your answer</summary>

Handoff rises from 127 to 151, a gain of 24. Verification rises from 136 to 162, a gain of 26. You need both workloads to recover the pooled gain.

</details>

## Go further

Use the [single-worker procedure](../docs/live.md) and the Phase 8.6 guide for `make live-phase86`. Preserve the priority-only arm, probability-vector checks and cold registration cost. The earlier scheduling study uses generative traffic with different deadlines.

- **4 · 1 L4** · [Latency and starvation by class](../results/2026-12-09-l4-scheduling/report.md) · [Procedure](../docs/phase4-scheduling.md)
- **7 · 1 L4** · [Choosing a typed action](../results/2026-12-10-l4-decisions/report.md) · [Procedure](../docs/phase7-decisions.md)
- **8 · 1 L4** · [Paying for state registration](../results/2026-12-10-l4-state-reuse/report.md) · [Procedure](../docs/phase8-state-reuse.md)
- **8.5 · 1 L4** · [Context selection](../results/2026-12-11-l4-decision-context/report.md) · [Procedure](../docs/replay.md#phase-85-decision-context-replay)
- **8.6 · 1 L4** · [Admission under urgent load](../results/2026-12-11-l4-decision-scheduling/report.md) · [Procedure](../docs/replay.md#phase-86-decision-scheduling-and-overload)
