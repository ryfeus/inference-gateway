# Comparing scheduling across four service classes

The completed trial covers seven policies and 504 mixed-load requests. [Measured class latencies, fairness and long waits](../results/2026-12-09-l4-scheduling/report.md)

Run `make live-phase4` with an authorized, managed Oregon lab host and the AWS Session Manager plugin on PATH. The controller runs locally, opens an SSM tunnel to the host's loopback-only vLLM port, and retains synthetic request traces and results in the private lab archive. Serving uses the pinned Phase 3 Qwen revision, BF16 eager execution, a 2,048-token per-iteration budget, eight sequence slots, and 0.85 GPU memory utilization. The local client times the replay and all policies through the same tunnel. [Phase 3 results](../results/2026-12-09-l4-prefill/report.md) · [Workload configuration](../experiments/scheduling.json)

The controller first replays Phase 3's uncached, 8,448-context comparison with four incumbent streams and four 8,208-token arrivals. The mixed-class run uses an 18,432-token context to fit the background workload. Native GPU prefix caching is enabled for every mixed-class policy. Before each trace the controller clears the cache, seeds four class-specific prefixes, and excludes seed requests from timing and counters.

| Class | Input | Output | Native priority | Seeded prefix | First-token deadline |
|---|---:|---:|---:|---:|---:|
| Generative routing | 4,096 | 10 | −10 | 3,072 | 5 s |
| Interactive | 8,192 | 500 | 0 | 6,144 | 12 s |
| Background agent | 16,384 | 1,024 | 10 | 12,288 | 30 s |
| Offline evaluation | 8,192 | 2,048 | 20 | 4,096 | 45 s |

Each repeat injects 24 requests in three open-loop waves. Each class supplies three requests with a seeded prefix and three with unique prompts. Token IDs vary by repeat and match across policies. The offered trace never waits for an earlier request to finish. Input order within each wave and the 30-second first-token threshold are fixed in the experiment. Policy and engine order rotate between repeats. The engine settings, API usage, server counters, stream events, scheduled arrivals, dispatch times and completions are retained.

## Where policies act

- **Native FCFS, native priority and native longest cached prefix** submit requests as they arrive. vLLM selects waiting work and controls every token iteration. Lower numeric priority runs first. The cache-aware engine ranks eligible waiting requests by actual cached tokens, breaking ties by arrival. A 32-request window covers the entire trace and a zero occupancy threshold enables ranking throughout. [vLLM scheduler implementation](https://github.com/vllm-project/vllm/blob/v0.35.0/vllm/v1/core/sched/scheduler.py)
- **Gateway FIFO, shortest remaining prefill, earliest deadline and fair admission** keep at most eight requests in flight to a native FCFS engine. This experimental admission queue runs in the load client. FIFO provides the same-cap control. Shortest prefill ranks input length minus the seeded prefix expected to be resident. The estimate can miss evictions. Earliest deadline uses absolute arrival plus the configured first-token allowance. Fair admission chooses the class with the fewest requests admitted in the trace, using arrival order for ties. Once a request waits 12 seconds at the gateway, overdue requests take precedence in arrival order. A busy engine can keep a slot occupied beyond 12 seconds.

## Metrics

TTFT and completion latency start at scheduled arrival and include admission, transport, engine queuing and generation. Per-stream token gaps use adjacent single-token deliveries. The class gap statistic is the median of per-stream p95 values. Throughput divides actual generated tokens by the common trace drain time. Cache reuse uses per-request cached tokens in final API usage, checked against before-and-after native metrics. Half-second queue samples distinguish requests waiting at the gateway from requests waiting inside the engine.

For each request, efficiency is its isolated completion time divided by mixed-load completion time for the same class and warm/cold condition. Each class contributes its median efficiency to Jain's index. Also report worst-class efficiency, deadline breaches, the longest first-token wait, later arrivals reaching a first token first, and requests waiting over 30 seconds for their first token. A finite, fully drained trace can expose long delays but cannot prove or rule out indefinite starvation. Class and policy summaries take medians of the three repeat statistics. Event counts are summed.

The TTFT hypothesis uses an eight-lane FCFS queue forecast made at arrival from earlier work and isolated service times. It adds measured isolated cold prefill for the exact input or suffix size, the measured warm-path delta for GPU lookup and attention over cached context, and prior admission-selection overhead. The warm delta can be negative when measurements vary. External restoration is zero. No future completions enter the forecast. Report prediction bias and mean absolute error, including errors from contention, reordering and changing cache residency.

The private run directory contains a checksum manifest for the retained evidence. Rebuild the CSVs locally with `uv run --extra trial python benchmarks/scheduling_report.py RUN/out --output OUTPUT_DIR`. If a trial is interrupted, stop its original controller before resuming against the same instance with `uv run --extra trial python scripts/run_scheduling.py INSTANCE BUCKET --resume .lab/RUN`. Completed groups are identified by their completion marker and incomplete groups are retained separately.
