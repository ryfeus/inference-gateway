# Lab 02 · Fit more prefixes in memory

[Course](../README.md) · [Previous](01-goodput.md) · [Next](03-scheduling.md)

**Would you lower cache precision to serve more callers?** A transformer reuses key and value (KV) tensors for repeated prompt prefixes. Compressing each entry can keep a larger working set resident. A cache hit alone tells you little about correctness or queueing.

Reuse the two-clock thinking from Lab 01. Here the target is a correct decision within 150 ms. Compare FP8 and BF16 at a fixed 2.53125 GiB cache budget, with 24 active prefixes of 1,024 tokens each.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-11-l4-cache-pressure/pressure.csv") as f:
    for r in csv.DictReader(f):
        if r["working_set"] == "24" and r["mode"] in {"bf16", "fp8"}:
            print(r["mode"], r["full_hits"], "full hits,",
                  r["correct_on_time"], "timely of", r["offers"])
PY
```

### Expected output

```text
bf16 21 full hits, 36 timely of 99
fp8 82 full hits, 82 timely of 99
```

FP8 delivered 46 more answers within the limit. BF16 delivered more timely answers than it had full hits. Some work can fit the deadline even if the engine has to recompute part of the prompt. Matching totals for FP8 do not establish that the two sets contain the same requests.

![Cache pressure as the number of active prefixes grows](../results/2026-12-11-l4-cache-pressure/cache-pressure.png)

## Your turn

Replace 24 with 16, then 40. Where is the largest gain in timely answers? Why keep a full computation control?

<details>
<summary>Check your answer</summary>

Both delivered 48/66 at 16. At 40, BF16 delivered 33/165 and FP8 delivered 56/165. The biggest gain came at 24, where the capacity difference mattered most. Full computation helps distinguish cache effects from output changes due to batching.

</details>

## Go further

For [one L4](../docs/live.md), the relevant targets are `make live-phase2` and `make live-phase2b`. Review the individual run budgets before collecting each. Compare long prefill bursts and knowledge restoration separately because they change the work the engine performs.

- **2 · 1 L4** · [Reusing the same prompt](../results/2026-12-09-l4-prefix-cache/report.md) · [Procedure](../docs/phase2-prefix-cache.md)
- **2B · 1 L4** · [What happens when the cache fills](../results/2026-12-11-l4-cache-pressure/report.md) · [Procedure](../docs/phase2b-cache-pressure.md)
- **3 · 1 L4** · [Long prompts during active decode](../results/2026-12-09-l4-prefill/report.md) · [Procedure](../docs/phase3-prefill-contention.md)
- **6 · 1 L4** · [Knowledge storage and answer quality](../results/2026-12-10-l4-knowledge/report.md) · [Procedure](../docs/phase6-knowledge-caching.md)
