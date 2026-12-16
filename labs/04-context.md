# Lab 04 · Choose the evidence for a decision

[Course](../README.md) · [Previous](03-scheduling.md) · [Next](05-contracts.md)

**Which model would you choose if a wrong action is expensive?** The constructed sessions contain corrections. Each newer update supersedes older evidence. A summary that selects the latest matching update can perform especially well here.

Compare the same summary policy on the two Qwen arms with prefix caching enabled. As in Lab 03, require the chosen action to be correct and on time. Compute the rate from elapsed seconds to keep speed separate from coverage.

## Try it locally

Use Python 3.12 from the repository root. This calculation reads published tables and runs without network access.

```bash
python3 - <<'PY'
import csv

with open("results/2026-12-11-l4-generative-decisions/policies.csv") as f:
    for r in csv.DictReader(f):
        if (r["policy"], r["mode"]) == ("summary", "on"):
            wins = int(r["correct_on_time"])
            print(r["model"], f"{wins}/{r['offered']}", f"{wins/float(r['seconds']):.2f}/s")
PY
```

### Expected output

```text
qwen3 46/48 20.02/s
qwen35 48/48 18.24/s
```

Qwen3 returned correct answers faster in aggregate. Qwen3.5 got two more offers right by the deadline. The 48 offers are 24 unique cases repeated twice. None of the summary prompts recorded prefix hits, so these figures cannot establish a cache benefit.

## Your turn

Switch the mode to `"off"`. Did enabling the cache increase the number of correct on-time answers for either model? What happens when earlier facts also matter?

<details>
<summary>Check your answer</summary>

Counts stay at 46 and 48. A latest-only summary can discard independent constraints. The Phase 9C verification trace is the follow-up for cumulative evidence. Phase 9B separately tests whether action embeddings can be reused when the catalog changes.

</details>

## Go further

The [single-worker setup](../docs/live.md) supports sequential arms. Follow Phase 9A for the required arm order and the tokenizer anchors. Keep the [versioned inputs](../experiments/agent-decisions-v1.json) and [held-out workflows](../experiments/agent-replay-v1.json) separate.

- **9A · 1 L4** · [Generative decision baselines](../results/2026-12-11-l4-generative-decisions/report.md) · [Procedure](../docs/replay.md#phase-9a-generative-decision-replay)
- **9B · 1 L4** · [Caching candidate encodings](../results/2026-12-11-l4-candidate-reuse/report.md) · [Procedure](../docs/replay.md#phase-9b-candidate-reuse)
- **9C · 1 L4** · [Constructed agent workflows](../results/2026-12-11-l4-trace-replay/report.md) · [Procedure](../docs/replay.md#phase-9c-realistic-agent-trace-replay)
