# Lab 07 · Trace a cache miss through a routing policy

[Course](../README.md) · [Previous](06-simulation.md) · [Next](08-recovery.md)

**Can a single wrong placement change an entire sweep?** Each replica stores a finite set of KV entries. Sending a request to a cold replica can displace a prefix that a later request needs. That later miss can evict another entry.

Hold the request order and cache capacity fixed. Compare the remaining-work router under a clean run, one forced cold placement per repeat and a matched delay that leaves the cache alone.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-12-l4-routing/groups.csv") as f:
    rows = [r for r in csv.DictReader(f)
            if (r["arm"], r["order"], r["policy"]) == ("tight", "cycle", "remaining")]
for shock in ("clean", "cold", "delay"):
    cells = [r for r in rows if r["shock"] == shock]
    print(shock, sum(int(r["wins"]) for r in cells),
          "of", sum(int(r["offered"]) for r in cells))
PY
```

### Expected output

```text
clean 768 of 768
cold 229 of 768
delay 762 of 768
```

Delay alone left 762 timely answers. The forced cold placement left 229. Compare computed prompt tokens and per-sweep results to trace the feedback. The serial schedule is part of the experiment. Lab 09 will change it.

![Changes in delivery after one cold placement](../results/2026-12-12-l4-routing/cascade.png)

## Your turn

Change `tight` to `spare`. How many deadlines does one extra cache record per worker recover after the forced placement?

<details>
<summary>Check your answer</summary>

The spare condition delivers 762/768, recovering 533. The working set and order matter. The result does not imply that adding one record will always stop a cascade.

</details>

## Go further

Try the [CPU pilot](../docs/phase15-routing.md#reproduce-the-cpu-pilot) first. The [two-worker setup](../docs/live.md) supports `make live-phase15`. Phase 17A uses one worker. For 17A and 17B, [prepare the pinned trace locally](../docs/phase17a-residency.md#prepare-the-paired-inputs) before renting hardware. Keep the serial intervention separate from the public trace.

- **14 · 2 L4s** · [Moving prefill off the decode worker](../results/2026-12-12-l4-disaggregation/report.md) · [Procedure](../docs/phase14-disaggregation.md)
- **15 · Simulation** · [Predicting cache feedback](../results/2026-12-12-routing-pilot/report.md) · [Procedure](../docs/phase15-routing.md)
- **15 · 2 L4s** · [Routing under cache pressure](../results/2026-12-12-l4-routing/report.md) · [Procedure](../docs/phase15-routing.md)
- **17A · 1 L4** · [Keeping a prefix resident](../results/2026-12-13-l4-residency/report.md) · [Procedure](../docs/phase17a-residency.md)
- **17B · 2 L4s** · [Paying for a second copy](../results/2026-12-13-l4-replication/report.md) · [Procedure](../docs/phase17b-replication.md)
