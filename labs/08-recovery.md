# Lab 08 · Count who pays for recovery

[Course](../README.md) · [Previous](07-placement.md) · [Next](09-batching.md)

**When should a refused request switch replicas?** The test client can prove that the primary refused the request before submission. It has one original deadline. A warm fallback already has the prefix. A cold fallback must compute it while other users wait.

Filter the experiment to saturation and explicit pre-dispatch refusals. Count the target once per group, then separately count timely answers for callers already using the fallback.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-13-l4-failover/groups.csv") as f:
    rows = [r for r in csv.DictReader(f) if r["fault"] in {"saturation", "429", "503"}]
for policy in ("reject", "wait", "warm", "cold"):
    cells = [r for r in rows if r["policy"] == policy]
    targets = sum(int(r["target_won"]) for r in cells)
    others = sum(int(r["existing_wins"]) for r in cells)
    print(policy, f"{targets}/{len(cells)}", others)
PY
```

### Expected output

```text
reject 0/72 1296
wait 36/72 1296
warm 72/72 1296
cold 54/72 990
```

Warm fallback recovered every target without reducing the other 1,296 timely answers. Cold fallback gained 54 targets over rejection but lost 306 other timely answers across these conditions. Preloading a model and preloading a prefix are distinct costs.

## Your turn

Compare cold fallback with waiting. How many additional targets and how many fewer timely responses do these two cohorts contribute together?

<details>
<summary>Check your answer</summary>

Cold fallback adds 18 targets and loses 306 other answers, a net loss of 288 across the two cohorts. The 270 lost answers reported for a busy cold 8K fallback are a narrower slice. Do not add them again.

</details>

## Go further

The [loopback arrival trial](../docs/phase21-arrival-timing.md) needs no GPU. For the [pair](../docs/live.md), `make live-phase19` exercises the experimental client. An ambiguous disconnect cannot establish that a request was never submitted. The ordinary gateway makes a single attempt. Review tier budgets and overhead before assigning a fallback deadline.

- **19 · 2 L4s** · [Failover after a refusal](../results/2026-12-13-l4-failover/report.md) · [Procedure](../docs/phase19-failover.md)
- **20 · 2 L4s** · [Prefill budgets by tier](../results/2026-12-13-l4-tier-budgets/report.md) · [Procedure](../docs/phase20-tier-budgets.md)
- **21 · 2 L4s** · [Forwarding and admission overhead](../results/2026-12-14-l4-gateway-overhead/report.md) · [Procedure](../docs/phase21-gateway-overhead.md)
- **21 · Loopback** · [Arrival timing with fixed responders](../results/2026-12-14-cpu-arrival-timing/report.md) · [Procedure](../docs/phase21-arrival-timing.md)
