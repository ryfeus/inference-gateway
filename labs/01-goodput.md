# Lab 01 · Count useful answers

[Course](../README.md) · [Next](02-memory.md)

**If every request finishes, has the server done a good job?** Imagine a routing decision that arrives after its caller has already timed out. The server can count it as a completion. The caller cannot use it.

Start with two clocks. Time to first token (TTFT) measures the initial wait. Completion time includes the rest of the response. In this workload, a request earns credit only when it meets both class deadlines. **Attainment** divides those successes by all offers. **Goodput** divides them by elapsed time, including the drain after arrivals slow down.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-10-l4-overload/repeats.csv") as f:
    rows = list(csv.DictReader(f))

for policy in ("unbounded", "token-budget"):
    runs = [r for r in rows if r["policy"] == policy]
    offers = sum(int(r["offered"]) for r in runs)
    done = sum(int(r["completed"]) for r in runs)
    wins = sum(int(r["successful"]) for r in runs)
    print(policy, done, "completed,", f"{wins}/{offers}", f"timely ({wins/offers:.1%})")
PY
```

### Expected output

```text
unbounded 108 completed, 29/108 timely (26.9%)
token-budget 52 completed, 52/108 timely (48.1%)
```

The cap limited outstanding work to 49,152 tokens. That freed enough capacity for 23 additional timely responses. Dropping the 56 rejections from the denominator would make the capped policy look perfect. Three repeats contribute 36 offers each.

![Goodput and backlog by admission policy](../results/2026-12-10-l4-overload/goodput-and-backlog.png)

## Your turn

Add `"cache-aware"` to the loop. Then compute the median of `60 * float(r["request_goodput"])` over the three repeats for each policy. Does the policy with the most timely responses also deliver them at the highest rate?

<details>
<summary>Check your answer</summary>

Cache-aware admission delivered 50/108 on time at a median of 2.82 per minute. The token budget delivered 52/108 at 2.70 per minute. The amount of time each policy needed to drain changes the ranking.

</details>

## Go further

[One L4](../docs/live.md) can run the baseline with `make live`. For overload, read the scheduling prerequisites in the Phase 5 procedure before `make live-phase5`. Keep the same offered schedule across policies.

- **1 · 1 L4** · [Baseline throughput and first-token latency](../results/2026-12-09-l4/report.md) · [Procedure](../docs/replay.md)
- **5 · 1 L4** · [Admission, deadlines and recovery](../results/2026-12-10-l4-overload/report.md) · [Procedure](../docs/phase5-overload.md)
