# Lab 05 · Preserve the generation contract

[Course](../README.md) · [Previous](04-context.md) · [Next](06-simulation.md)

**Is a tokenized prompt enough to specify a legal action?** A gateway may tokenize once and forward token IDs to different engines. A grammar constrains the allowed response strings. A syntactically valid JSON object can still name an action outside the catalog.

Use the two engines as separate checks. Compare the public chat request, token IDs with the constraint, and bare IDs. Here `repeat=all` already pools the three repeats.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-12-l4-engine-contract/summary.csv") as f:
    rows = [r for r in csv.DictReader(f)
            if r["kind"] == "decision" and r["repeat"] == "all"]
for engine in ("vllm", "sglang"):
    arms = {r["arm"]: int(r["wins"]) for r in rows if r["engine"] == engine}
    print(engine, arms["chat"], arms["tokens"], arms["bare"],
          "lost", arms["tokens"] - arms["bare"])
PY
```

### Expected output

```text
vllm 108 108 63 lost 45
sglang 108 108 63 lost 45
```

Each arm saw 144 offers per engine. Constrained tokens preserved the count of correct timely decisions. Removing the grammar lost 45. Equivalent counts alone cannot establish identical token sequences. The CPU profile tests exact token paths separately from legal decoded strings.

## Your turn

Sum `valid` for the bare arm on just one engine. How many offers were invalid? Why does this differ from the 45 lost successes?

<details>
<summary>Check your answer</summary>

There were 57 invalid responses out of 144. The 45 is a difference in correct timely outcomes across arms. Those two measures have different baselines. Parsing the JSON alone would miss illegal arguments.

</details>

## Go further

Start with the [local adapter tests](../tests/unit/test_live_contract.py). The portable grammar replay needs the pinned tokenizer. The optional [two-worker procedure](../docs/live.md) runs `make live-phase16`. The earlier single-worker guides cover model serving and gateway admission.

- **10 · 1 L4** · [SGLang and vLLM](../results/2026-12-11-l4-sglang/report.md) · [Procedure](../docs/phase10-sglang.md)
- **11 · 1 L4** · [Direct and gateway decisions](../results/2026-12-11-l4-unified-gateway/report.md) · [Procedure](../docs/phase11-gateway.md)
- **16 · CPU replay** · [Request translation and legal continuations](../results/2026-12-12-engine-contract/report.md) · [Procedure](../docs/phase16-engine-contract.md)
- **16 · 2 L4s** · [Generation contracts on two engines](../results/2026-12-12-l4-engine-contract/report.md) · [Procedure](../docs/phase16-engine-contract.md)
