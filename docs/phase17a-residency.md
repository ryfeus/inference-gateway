# Phase 17A · Replaying prefix residency

[Trial contract](../plans/phase17a-prefix-residency.md#frozen-trial) · [Pressure controls](phase2b-cache-pressure.md) · [Lab lifecycle](live.md)

## Prepare the paired inputs

Use the [Mooncake FAST’25 tool-agent trace](https://github.com/kvcache-ai/Mooncake/tree/f6efa278f3378df138c344f24754ace021e0f8e4/FAST25-release), released by the Mooncake authors for cache evaluation. Cite Qin et al., [Mooncake, FAST ’25](https://www.usenix.org/conference/fast25/presentation/qin). The release describes simulation and evaluation with anonymized data. Keep the original outside the checkout. The repository license alone does not establish redistribution terms for the dataset.

From the repository root, prepare the private window explicitly. Ordinary verification uses small generated fixtures.

```bash
mkdir -p .lab/17a
trace=$(mktemp)
curl -fsSL https://raw.githubusercontent.com/kvcache-ai/Mooncake/f6efa278f3378df138c344f24754ace021e0f8e4/FAST25-release/traces/toolagent_trace.jsonl -o "$trace"
python3 benchmarks/residency_cases.py "$trace" .lab/17a/replay.json
```

The transformation checks the full file digest, selects the first 27 arrivals and keeps their order and timing. It caps inputs at 16,384 and outputs at 16 tokens, assigns each observed block a compact key and generates 512 deterministic synthetic token IDs per key and repeat, trimming each last block. The first 12 blocks of offer five define the hot group. The public score checks exact output lengths, usage and stream completion. It cannot measure semantic quality. The separate labeled workload tests retrieval from a shared system prompt with a tool definition. The first generated token must decode to the expected letter after stripping whitespace. Each offer generates four tokens even if the model emits an end marker.

[Input digests](../experiments/residency-inputs.json) cover the scheduled time, logical role, request name, length, output bound, label and token-ID digest of each ordered offer. The refresh digest adds the internal traffic. For each seed and length, the reducer checks the entire list before scoring. Group construction and model startup are outside the measured time. All logical requests, starting with the cold construction, count. Each segment uses one serial FIFO with fixed release times. Metric reads between responses can delay dispatch. All queueing since scheduled release counts toward both deadlines.

## Live run and recovery

Obtain the approval described in the [shared protocol](live.md) for each new trial. Use the single-host plan, provisioning and cleanup commands in the lab lifecycle. After provisioning, run `make live-phase17a`. The SSM worker serializes engines with the GPU lock. The arm order is native, hold, refresh, off, older native, LMCache MP and older off. Each arm writes an independent checkpoint. A failed command preserves partial evidence. Resume collection with `python3 scripts/run_live.py --resume .lab/<run>` on the original invocation. A deliberate diagnostic rerun accepts `LAB_PHASE17A_ARM` with an arm from `benchmarks/residency_cases.py`. Never concatenate duplicate attempts. The reducer accepts a complete verified invocation or the narrowly defined recovery below.

The worker binds a temporary copy of each installed block pool with [the observer](../benchmarks/residency_pool.py) appended. The same eviction observer runs for each engine. It counts successful hash removals within a segment. The hold condition alone takes extra references using the pool's existing `touch` operation on full blocks of the selected prefix. It checks identity and reference counts before releasing them at the drained reset boundary. A cold read after reset checks that the segment cannot leak into the next one. This combination tests a bounded lifetime in a modified single-worker engine. It cannot establish a stock serving API or behavior of a replica after failover.

The host condition uses the Phase 2B MP connector with legacy CUDA IPC, verifies its actual HTTP routes and probes the controller request on loopback. The [controller documentation](https://docs.lmcache.ai/kv_cache_management/pin.html) describes an in-process connector. An unsupported MP endpoint says nothing about other builds. The trial clears idle L1 between segments and keeps host loads distinct from GPU hits.

## Reduce the private archive

After checking the restored manifest, release the worker promptly. Verify instance termination, root-volume deletion and removal of the matching schedule. The following reduction runs locally with the restored evidence.

```bash
uv run --frozen python benchmarks/residency_report.py .lab/<run>/out .lab/17a/tables
uv run --frozen --extra trial python benchmarks/residency_figure.py .lab/17a/tables
```

The December 13 run reached LMCache after five successful arms. The default MP transport needs extensible cache allocation, which conflicts with an explicit GPU byte budget. Startup failed before the first offer. On the same host, the remaining cache-off control ran separately, then the MP retry used `lmcache.mp.use_vmm_api=false` to preserve the fixed capacity. The original Phase 2B mode still uses its default. To reduce the three verified archives, run the following command with their private directories, then generate the figure as above.

```bash
uv run --frozen python benchmarks/residency_report.py .lab/<initial>/out .lab/17a/tables \
  --completion .lab/<old-off>/out .lab/<lmcache>/out
```

The two completion archives must each contain only the requested arm. The reducer checks the original startup error, absence of measurements for the two missing arms, matching model and device evidence, exact window, launch settings and input digests.

`delivery.csv` separates each class, repeat and workload. The pooled rate divides total timely valid answers by summed elapsed seconds through each drain. The class rows share that denominator. Internal refresh requests contribute to cost and elapsed time only. Device seconds approximate busy time by weighting 100 ms utilization samples by overlap with serial service. The driver samples a moving window, so brief queries can have noisy estimates. Service seconds include loopback overhead. Stream gaps use the observed token timestamps.

`hot.csv` records labeled hot queries before and after pressure. `segments.csv` reports exact output agreement with the matching cache-off build, pool and host counters. `schedules.csv` compares scheduler positions against computed prefill plus decode, including the warm-up and release probes. `paired.csv` evaluates the registered delivery rule on within-repeat differences. A positive median needs both objectives and no net reduction in other on-time answers. A raw hit-rate increase alone does not pass that test.
