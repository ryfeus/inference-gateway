# Evidence for *The model is the easy part*

[Course](../README.md) · [All reports](../results/README.md#experiment-directory) · [Check the two-L4 counts](#two-l4-admission)

Start with [Lab 01](../labs/01-goodput.md). On one L4 the token budget raised timely answers from 29 to 52 out of 108. On two L4s with a shared prefix, it cut timely answers from 86 to 81. Counting by class explains how the same policy helped interactive callers in the second experiment.

## How to reproduce a result

- **Check published numbers.** Run `python3 scripts/check_repository_rails.py` from the repository root, then run the Python examples in the labs or below. They read local data and need no GPU or credentials.
- **Replay a simulation.** After `make setup`, run the [four-worker simulation](phase12-simulation.md) or [forecast comparison](phase18-fleet-planning.md). Both use the published inputs. For the [historical cost calculation](phase24-cost.md), run `make phase24` in the trial environment.
- **Collect new measurements.** The article's four shell commands cover the single-L4 baseline. First follow the [AWS setup and cleanup guide](live.md) for the account, region, `LAB_STATE_BUCKET`, storage initialization, budget and teardown. Each live command below assumes its own approved hardware and prepared inputs. These runs incur charges. The public launcher has been tested offline. Original worker archives are unavailable here, so [some reductions](replay.md#historical-evidence-and-public-files) require your own collection.

## Where each section leads

**The logic around the model** and **Why web-app instincts mislead** introduce four decisions. Follow a request through [admission](../src/inference_lab/admission.py) and [forwarding](../src/inference_lab/main.py), then compare the [batching](../benchmarks/prefill_contention.py), [cache](../benchmarks/prefix_cache.py) and [placement](../benchmarks/route_cases.py) experiments. The [INV517 overview](../results/README.md#how-this-relates-to-reinvent-inv517) separates the session's examples from measurements in this lab.

**What INV517 showed** covers two further tests. In [Lab 05](../labs/05-contracts.md) check [grammar and token results](../results/2026-12-12-l4-engine-contract/report.md) against the [engine contract](../benchmarks/engine_contract.py). Run [`make live-phase16`](phase16-engine-contract.md) on two L4s. For capacity planning, compare the [forecast results](../results/2026-12-12-simulated-planning/report.md) with the [planner](../benchmarks/fleet_planner.py) and the [validation limits](#what-to-take-away).

**You can reproduce this on one or two GPUs** starts with [the concurrency sweep](../results/2026-12-09-l4/report.md). [`make live`](live.md) runs the [baseline driver](../benchmarks/trial.py) on one L4. Use the 1,616-token rows for the article's table. The links below open the procedures for the other trials.

| Article section and measured result | Implementation | Collection or replay |
|---|---|---|
| Batching · [Ongoing stalls and new arrivals](../results/2026-12-09-l4-prefill/report.md) | [Chunk settings](../scripts/phase3-trial.sh) | One L4 · [`make live-phase3`](phase3-prefill-contention.md) |
| Batching · [Shared and dedicated tiers](../results/2026-12-13-l4-tier-budgets/report.md) | [Tier cases](../benchmarks/tier_cases.py) | Two L4s · [`make live-phase20`](phase20-tier-budgets.md) |
| Batching · [Prefill and decode split](../results/2026-12-12-l4-disaggregation/report.md) | [Replica controls](../benchmarks/split_cases.py) | Two L4s · [`make live-phase14`](phase14-disaggregation.md) |
| KV cache · [GPU, RAM and recomputation](../results/2026-12-09-l4-prefix-cache/report.md) | [Engine setup](../serving/phase2-engine.sh) | One L4 · [`make live-phase2`](phase2-prefix-cache.md) |
| KV cache · [BF16 and FP8 under pressure](../results/2026-12-11-l4-cache-pressure/report.md) | [Pressure trial](../benchmarks/cache_pressure.py) | One L4 · [`make live-phase2b`](phase2b-cache-pressure.md) · [Lab 02](../labs/02-memory.md) |
| KV cache · [Residency under eviction](../results/2026-12-13-l4-residency/report.md) | [Residency controls](../benchmarks/residency_cases.py) | One L4 · [`make live-phase17a`](phase17a-residency.md) |
| KV cache and routing · [Proactive copies](../results/2026-12-13-l4-replication/report.md) | [Replication rules](../benchmarks/replication_cases.py) | Two L4s · [`make live-phase17b`](phase17b-replication.md) |
| Queueing · [Overload](../results/2026-12-10-l4-overload/report.md) and [cost per timely answer](../results/2026-12-14-cost/report.md) | [Admission experiment](../benchmarks/overload.py) · [Cost reducer](../benchmarks/cost_report.py) | One L4 · [`make live-phase5`](phase5-overload.md) · [Lab 01](../labs/01-goodput.md) · [Lab 10](../labs/10-economics.md) |
| Queueing · [Priority by class](../results/2026-12-09-l4-scheduling/report.md) | [Scheduling policies](../benchmarks/scheduling.py) | One L4 · [`make live-phase4`](phase4-scheduling.md) |
| Queueing · [Gateway limits](../results/2026-12-11-l4-unified-gateway/report.md) | [Gateway trial](../benchmarks/gateway_trial.py) | One L4 · [`make live-phase11`](phase11-gateway.md) |
| Queueing · [Forwarding and bursts](../results/2026-12-14-l4-gateway-overhead/report.md) | [Benchmark relay](../benchmarks/overhead_proxy.py) | Two L4s · [`make live-phase21`](phase21-gateway-overhead.md) |
| Routing · [Warm placement, hotspots and cascades](../results/2026-12-12-l4-routing/report.md) | [Placement rules](../benchmarks/route_cases.py) | Two L4s · [`make live-phase15`](phase15-routing.md) · [Lab 07](../labs/07-placement.md) |
| Recovery · [Pre-dispatch refusals](../results/2026-12-13-l4-failover/report.md) | [Failover client](../benchmarks/failover_trial.py) | Two L4s · [`make live-phase19`](phase19-failover.md) · [Lab 08](../labs/08-recovery.md) |
| Cache, routing and recovery · [Continuous batching reruns](../results/2026-12-14-l4-batching/report.md) | [Batched trial](../benchmarks/batching_trial.py) | Two L4s · [`make live-phase23`](phase23-batching.md) · [Lab 09](../labs/09-batching.md) |
| Routing · [Four simulated workers](../results/2026-12-11-simulated-fleet/report.md) | [Simulator](../benchmarks/fleet_sim.py) | CPU · [Run the sweep](phase12-simulation.md) · [Lab 06](../labs/06-simulation.md) |
| Fleet planning and burst timing · [Five-L4 validation](../results/2026-12-14-l4-validation/report.md) | [Planning](../benchmarks/validation_planning.py) · [Arrivals](../benchmarks/validation_arrivals.py) | One pair and three independent L4s · [Run all four roles](phase22-validation.md#dispatch-and-collect) |
| Scaling · [Three L40S comparisons](../results/2026-12-15-l40s-scale/report.md) | [Scale trial](../benchmarks/scale_trial.py) | One L40S · [`make live-phase26`](phase26-scale.md) · [Lab 10](../labs/10-economics.md) |

## Two-L4 admission

[Download the aggregate CSV](two-l4-admission.csv). Each policy saw three [36-request ramps](../experiments/overload.json) in Oregon on December 15, 2026. Two L4s served Qwen3-4B-Instruct-2507 in BF16 with vLLM 0.35.0. Requests shared system text and 48 tool descriptions within each repeat. Both policies alternated workers. The budget reserved prompt tokens plus the output limit against a 49,152-token cap per worker. A request that would exceed the cap received HTTP 429 without a retry.

| Policy | Routing | Interactive | Background | Offline | Total on time | HTTP 429 |
|---|---:|---:|---:|---:|---:|---:|
| Forward (`forward`) | 27/27 | 12/27 | 20/27 | 27/27 | 86/108 | 0 |
| Token cap (`budget`) | 27/27 | 18/27 | 16/27 | 20/27 | 81/108 | 27 |

The cap gained six timely interactive answers and lost four background and seven offline answers. All 81 admitted requests met both deadlines. A win required a valid, nonempty stream within the class deadlines for first text and completion. Refusals stay in the denominator. The trial did not score answer quality.

Sum the three numbered repeats for one class or `all`. The `pooled` rows already contain those sums. This check reproduces the table from the per-class rows.

```bash
python3 - <<'PY'
import csv

with open("docs/two-l4-admission.csv", newline="") as f:
    rows = list(csv.DictReader(f))
for policy in ("forward", "budget"):
    parts = [r for r in rows if r["policy"] == policy and r["repeat"] != "pooled"
             and r["kind"] != "all"]
    for kind in ("routing", "interactive", "background", "offline", "all"):
        group = [r for r in parts if kind == "all" or r["kind"] == kind]
        wins, offers, refused = (sum(int(r[k]) for r in group)
                                 for k in ("wins", "offers", "http429"))
        print(policy, kind, f"{wins}/{offers}", "refused", refused)
PY
```

**Limits.** Repeat 0 ran on the original pair and repeat 2 on a replacement pair. In repeat 1 the cap ran before a pause and forwarding ran on the replacement. The completed groups from the paused run survived, but its final host manifests are unavailable. This is a historical comparison. The distribution includes only these aggregate counts for this workload. The one-L4 overload trial and two-L4 overhead trial use different traffic.

## Reading the code examples

- **vLLM and LMCache.** The prefill flags show one setting in a sweep. The [trial wrapper](../scripts/phase3-trial.sh) sets the remaining engine options. For host restores use the [pinned image](../serving/phase2.env) and [launcher](../serving/phase2-engine.sh), which supply the cache size, chunk size, readiness check and connector address.
- **Token accounting and queue limits.** The `charge` excerpt condenses [the workload controller](../benchmarks/overload.py). Its rejection branch belongs inside a function. The [gateway admission controller](../src/inference_lab/admission.py) defines six classes, counts waiters and releases slots even on cancellation. [Request handling](../src/inference_lab/main.py) maps a full queue to 429 and a queue timeout to 504 before headers. The [burst experiment](../benchmarks/overhead_proxy.py) used eight active slots, eight waiting slots and a 150 ms queue timeout.
- **Routing.** The `rank` example sketches the [CPU model](../benchmarks/fleet_sim.py). For the 72 live probes, follow [prediction and selection](../benchmarks/route_cases.py) and the [two-worker client](../benchmarks/route_trial.py). The [batched reruns](phase23-batching.md) allow concurrent submissions. Use those for the 584/768 cascade result, the 4.38 s residency wait and the comparison of waiting with fallback.

## What to take away

- **Match the cache probes.** The [32K L4 measurements](../results/2026-12-09-l4-prefix-cache/report.md) of 99 ms resident and 10.72 s after reset share a prefix but use different suffixes. The host restore speedup uses a separate cache-off control with the same suffix as the restore. The [L40S trial](../results/2026-12-15-l40s-scale/report.md) matched return inputs across all three modes.
- **Separate measurement from simulation.** The [five L4s](../results/2026-12-14-l4-validation/report.md) supplied timing measurements. The pair ran the forwarding test. The planner ranked policies on eight simulated workers. Among policies without future information, forecasting led on recurring demand and reactive planning led when the peak arrived six hours early. No variant passed the adoption criteria.
- **Limit the scale claim to three tests.** The L40S run repeated chunked prefill, cache tier ordering and token budgets. The model, precision and GPU changed together, so their individual contributions remain unknown.
