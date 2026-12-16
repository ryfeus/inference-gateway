# Lab 10 · Price the answer that arrived on time

[Course](../README.md) · [Previous](09-batching.md) · [All results](../results/README.md)

**What should go in the denominator of a cost comparison?** Return to Lab 01. The server consumes compute while clearing its admitted backlog, including work that misses deadlines. Divide the full serving cost by successful responses. Sum cost and successes before division so a small repeat cannot dominate the result.

Use the pooled Phase 5 rows from the cost ledger. The historical calculation uses the Oregon reference rate and excludes startup, storage and networking.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-14-cost/costs.csv") as f:
    rows = {r["policy"]: r for r in csv.DictReader(f)
            if (r["phase"], r["repeat"], r["kind"]) == ("5", "pooled", "all")}
unit = {}
for p in ("unbounded", "token-budget"):
    unit[p] = float(rows[p]["compute_usd"]) / int(rows[p]["wins"])
    print(p, f"${unit[p]:.5f}")
print("saving", f"{1 - unit['token-budget']/unit['unbounded']:.1%}")
PY
```

### Expected output

```text
unbounded $0.01473
token-budget $0.00615
saving 58.3%
```

The capped policy drained sooner and delivered more timely answers. Both changes lowered the unit cost. A workload with zero timely answers has no finite cost per timely answer. The rate here describes a historical workload and billing assumption.

![Historical compute cost through drain](../results/2026-12-14-cost/overload.png)

## Your turn

Open the [L40S table](../results/2026-12-15-l40s-scale/summary.csv). Select `workload=ramp`, `repeat=pooled` and `kind=all`. Rank the original and scaled caps by `wins`, then by `timely_output_tokens`. Which would you choose?

<details>
<summary>Check your answer</summary>

The scaled cap delivers 57/108 versus 52/108, while the original delivers 47,100 timely tokens versus 39,488. The choice depends on whether complete responses or token volume matter more. The model and GPU changed together between the L4 and L40S studies.

</details>

## Go further

Run `make phase24` to reprice the portable observations and Phase 23 ledger on CPU. The [L40S trial](../docs/phase26-scale.md) uses one `g6e.2xlarge` and a different checkpoint. Review the [cost and teardown steps](../docs/live.md). Finish by writing down your own workload's deadline, quality check, offered load and cost denominator.

- **24 · Derived** · [Unit costs across nine experiments](../results/2026-12-14-cost/report.md) · [Procedure](../docs/phase24-cost.md)
- **26 · 1 L40S** · [Scaling to a larger checkpoint](../results/2026-12-15-l40s-scale/report.md) · [Procedure](../docs/phase26-scale.md)
