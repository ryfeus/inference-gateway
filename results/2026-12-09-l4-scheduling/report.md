# Scheduling four service classes on one L4

Native vLLM priority gave routing and interactive requests the fastest first tokens. Routing p95 fell from **189.1 to 4.8 seconds** relative to native first-come, first-served (FCFS), and interactive p95 fell from **190.0 to 7.8 seconds**. The cost was concentrated in offline evaluation. **All 18 offline requests waited over 30 seconds**, including some that arrived in the first wave. Gateway shortest-prefill admission delivered the highest median throughput at **72.8 output tokens/s** and the lowest offline p95 at **139.1 seconds**. [Policy measurements](policies.csv) · [Class measurements](classes.csv)

## First-token latency, fairness and starvation

The four class columns are p95 seconds from scheduled arrival to first token. Jain's index measures equality of relative slowdown across the four classes, with 1 indicating equal slowdown. Deadline misses use each class's first-token deadline. The last two counts cover all 72 requests per policy across three repeats.

| Policy | Routing | Interactive | Background | Offline | Jain | Output tok/s | Deadline misses | Waited >30 s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Native FCFS | 189.1 | 190.0 | 187.6 | 177.9 | 0.674 | 63.9 | 47 | 43 |
| Native priority | **4.8** | **7.8** | **61.4** | 161.4 | **0.906** | 71.5 | **31** | **30** |
| Native longest cached prefix | 192.0 | 191.9 | 174.3 | 185.0 | 0.703 | 68.5 | 45 | 44 |
| Gateway FIFO | 189.2 | 190.1 | 187.2 | 177.7 | 0.674 | 63.9 | 47 | 43 |
| Gateway shortest prefill | 87.9 | 138.6 | 189.4 | **139.1** | 0.840 | **72.8** | 45 | 36 |
| Gateway earliest deadline | 11.5 | 51.3 | 121.2 | 193.4 | 0.888 | 67.5 | 52 | **30** |
| Gateway fair with aging | 189.7 | 190.6 | 187.6 | 178.1 | 0.674 | 63.8 | 47 | 43 |

![First-token p95 and the number of requests waiting over 30 seconds for each policy and class](latency-and-starvation.png)

**Native priority** met 17 of 18 five-second routing deadlines and all 18 twelve-second interactive deadlines. Across repeats, routing p95 ranged from 4.6 to 4.9 seconds and interactive p95 ranged from 7.3 to 8.6 seconds. Twelve background requests and all 18 offline requests waited over 30 seconds. A request could see as many as 17 later arrivals receive a token first. Offline p95 still improved by 16.5 seconds over FCFS because FCFS also had a long tail. The 30-second count exposes the change for the rest of the class. Jain's index uses each class's median ratio of isolated to mixed completion time. Priority raised the worst-class efficiency from 0.7% to 12.8%, even as more offline requests waited. [Request timings and overtakes](requests.csv) · [Efficiency by class](classes.csv)

**Gateway earliest deadline** also kept every routing request below 30 seconds, yet 16 of 18 missed the tighter five-second routing deadline. Its controller could reorder only jobs still awaiting admission. Once all eight slots were occupied, the queue had to wait for a completion. Across all classes it missed 52 deadlines, the most of the seven policies. **Fair admission** dispatched the same 24-request arrival order as FIFO in all three repeats. Fourteen requests per repeat spent over 12 seconds awaiting admission. Aging gave overdue requests precedence at the next opening. It could neither reclaim an occupied slot nor bound time to first token. [Admission rules](../../benchmarks/scheduling.py) · [Per-repeat results](policy-repeats.csv)

**Native longest cached prefix** strongly favored the seeded requests. Across its 72 requests, median first-token time was 5.1 seconds for the 36 seeded requests and 145.7 seconds for the 36 cold ones. The longest individual wait was 227.7 seconds, the maximum in the experiment. The engine reused all but 64 of the 230,400 seeded prompt tokens available across its three repeats and recorded zero preemptions. Cache reuse and service-class priority selected different requests in this workload. [Per-request cache usage and wait times](requests.csv)

## Completion time, throughput and cache reuse

The four class columns give p95 end-to-end seconds. Cache hit percentage is the median repeat's reused fraction of all input tokens. Preemptions count native scheduler events summed across the three repeats. Each policy generated the same 21,492 output tokens per repeat. This makes throughput a measure of how quickly the policy drained the same work. [Class summaries](classes.csv) · [Engine counters](policy-repeats.csv)

| Policy | Routing | Interactive | Background | Offline | Input cache hits | Preemptions |
|---|---:|---:|---:|---:|---:|---:|
| Native FCFS | 191.8 | 234.8 | 265.0 | 315.7 | 20.8% | 7 |
| Native priority | 7.1 | 57.0 | 169.2 | 296.5 | 32.9% | 6 |
| Native longest cached prefix | 194.7 | 234.8 | 246.0 | 300.4 | 34.7% | 0 |
| Gateway FIFO | 191.4 | 234.5 | 264.6 | 315.0 | 20.8% | 7 |
| Gateway shortest prefill | 88.6 | 183.3 | 260.7 | 282.6 | 34.7% | 0 |
| Gateway earliest deadline | 12.2 | 114.8 | 212.4 | 314.8 | 34.7% | 11 |
| Gateway fair with aging | 191.9 | 235.2 | 265.2 | 315.8 | 20.8% | 7 |

Shortest-prefill admission sustained 72.6–73.6 output tokens/s across repeats. Longest cached prefix produced 74.5 tokens/s in the middle repeat and 68.5 in the other two. Shortest-prefill admission delivered 0.20, 10.16, 20.80 and 41.60 output tokens/s for routing, interactive, background and offline respectively. Native FCFS delivered 0.18, 8.91, 18.26 and 36.52. These class rates share the full trace duration. The offline class requested 2,048 output tokens per job and routing requested 10. Under shortest prefill, native cache reuse accounted for 37.5% of routing, interactive and background inputs and 25.0% of offline inputs. Under FCFS the corresponding shares were 12.5%, 12.5%, 25.0% and 25.0%. The class CSV also includes median first-token latency, admission latency, per-stream token gaps and deadlines for all 28 policy/class combinations. [Class measurements](classes.csv)

## Phase 3 replay and isolated class costs

The 2,048-token, eight-slot, cache-off replay used Phase 3's exact prompts, release barrier, 8,448-token context and pinned vLLM 0.35.0 image. All four existing streams remained live when the last new request returned its first token in all three repeats. Phase 3 measured from the GPU host. Phase 4 measured from the local controller over AWS Session Manager port forwarding, including for the historical replay. The tunnel and the new host are part of the cross-phase comparison. Every mixed-class policy used the same client path. [Phase 3 report](../2026-12-09-l4-prefill/report.md) · [Baseline data](baseline.csv)

| Metric | Phase 3 | Phase 4 replay |
|---|---:|---:|
| Four arrivals during decode, p95 first token | 6.21 s | 6.48 s |
| Existing streams during burst, p95 token gap | 463.5 ms | 519.7 ms |
| Quiet existing streams, p95 token gap | 35.2 ms | 36.9 ms |
| Four arrivals on idle engine, p95 first token | 6.21 s | 6.22 s |

Mixed-class trials extended the context to 18,432 tokens and enabled native GPU prefix caching. The table gives medians of two isolated measurements per condition. The tail-column probe processes an entirely cold prompt the size of the warm request's uncached suffix and generates one token. The cold and warm class controls generate the class's full output. [Calibration measurements](calibration.csv)

| Class | Input → output tokens | Seeded prefix | Cold TTFT | Warm TTFT | Cold tail TTFT | Cold → warm completion |
|---|---:|---:|---:|---:|---:|---:|
| Generative routing | 4,096 → 10 | 3,072 | 0.80 s | 0.31 s | 0.22 s | 1.07 → 0.60 s |
| Interactive | 8,192 → 500 | 6,144 | 1.75 s | 0.64 s | 0.39 s | 20.85 → 19.76 s |
| Background agent | 16,384 → 1,024 | 12,288 | 4.24 s | 1.70 s | 0.80 s | 48.54 → 46.09 s |
| Offline evaluation | 8,192 → 2,048 | 4,096 | 1.85 s | 1.07 s | 0.81 s | 81.78 → 81.23 s |

## How well the cost estimate predicted first-token time

At each arrival, the controller estimated queue delay with eight FCFS service lanes and the measured isolated completion times of earlier arrivals. It added the calibrated cost of the uncached prompt or suffix, the difference for warm GPU lookup and attention over cached context, and previously observed admission-selection time. All cache reuse in this trial came from GPU memory. External restoration time was zero.

Median repeat mean absolute errors were **59.0 s** for native FCFS, **50.6 s** for native priority, **63.5 s** for longest cached prefix, **58.9 s** for gateway FIFO, **39.5 s** for shortest prefill, **49.3 s** for earliest deadline and **59.0 s** for fair admission. Mean prediction bias was negative for every policy, from −59.0 to −16.2 seconds. Admission-selection measurements were all under 0.13 ms. In 47 of 504 requests, actual cached tokens differed from the count seeded at the start of the trace. Even shortest prefill, where all cache estimates matched, had 39.5 seconds of mean absolute error. Predicting queue delay from isolated service times missed the effects of concurrent decode, occupied slots and policy-specific reordering. [Forecast components per request](requests.csv) · [Error by policy and repeat](policy-repeats.csv)

## Workload and policy placement

One Oregon g6.2xlarge served Qwen3-4B-Instruct-2507 in BF16 eager execution with vLLM 0.35.0 on one NVIDIA L4. The mixed workload kept the Phase 3 budget of 2,048 batched tokens, eight sequence slots, and 0.85 GPU memory utilization. Three open-loop waves started at 0, 2 and 7.5 seconds. The last request arrived at 9.46 seconds. Each wave included all four classes. Each repeat used six requests per class, three sharing a warm prefix and three cold. Prompts, token counts and arrival times matched across policies within each repeat. Repeat two reversed which requests were warm. The engine cache was cleared and re-seeded before every trace. [Experiment settings](../../experiments/scheduling.json) · [Benchmark procedure](../../docs/phase4-scheduling.md)

Native FCFS, class priority and longest cached prefix acted inside vLLM. The native cache policy ranked eligible waiting requests by actual cached tokens and broke ties by arrival time. Its 32-request lookahead covered the whole trace. Native priority assigned −10, 0, 10 and 20 to routing, interactive, background and offline respectively. The lower number took precedence. The other policies ran in the local load client's admission queue, with up to eight outstanding requests to a native FCFS engine. FIFO controlled for that placement and cap. Shortest prefill ranked expected uncached tokens. Earliest deadline used absolute arrival time plus a class allowance of 5, 12, 30 or 45 seconds for routing, interactive, background or offline requests. Fair admission chose the least-admitted class and broke ties by arrival. After 12 seconds, it gave the oldest overdue request the next available slot. [Admission implementation](../../benchmarks/scheduling.py) · [Native scheduler](https://github.com/vllm-project/vllm/blob/v0.35.0/vllm/v1/core/sched/scheduler.py)

All latency starts at scheduled arrival and includes transport, admission and engine waiting. For each policy and class, p95 is interpolated over six requests in each repeat, then summarized by the median across three repeats. The 30-second indicator counts requests that had yet to receive their first token. A fixed, finite trace measures prolonged waits, with limited evidence about tail probabilities or indefinite starvation under sustained arrivals. Output throughput uses generated tokens divided by elapsed time until the last request completed. [Per-request timings](requests.csv) · [Per-class repeat data](class-repeats.csv) · [Policy repeat data](policy-repeats.csv)

## Evidence and reproduction

Run `make live-phase4` with an authorized host. Rebuild the data with `uv run --extra trial python benchmarks/scheduling_report.py PATH_TO_RUN/out --output OUTPUT_DIR`. The private archive for run `20261209T231555Z-a99b104a` contains 745 checksum-verified files and 21 completed MLflow policy records. The seven regenerated CSVs and figure matched the archived versions byte for byte. The SHA-256 of the checksum manifest is `6b6a8938a3ee2e03f9ddc5d1dc4b92b7a2af8d03d7b5429d67aa365362763b13`.

All 504 mixed-load requests returned their exact requested token counts, totaling 4,644,864 input and 451,332 output tokens. Across all 21 traces, per-request cached tokens summed to engine-reported hits, and the remaining prompt tokens matched the engine's computed-token counter. The 48 historical-control streams and 24 isolated calibration measurements were separate from the policy comparison. Median health round-trip times across the tunnel ranged from 39 to 49 ms by trace. The largest observed delay from scheduled arrival to the controller's arrival callback was 21.4 ms. [Baseline](baseline.csv) · [Calibration](calibration.csv) · [Policy repeat measurements](policy-repeats.csv)

The first gateway FIFO attempt stopped when a periodic metrics read disconnected. Its partial evidence remains in the private archive. The completed FIFO repeat started with a fresh cache on the same GPU after telemetry was isolated from the request task group. Every completed trace drained successfully. The updated sampler recorded zero missing periodic reads in the completed traces it monitored. Source hashes, settings, native metrics and raw stream events are retained alongside the results.

## Teardown and compute cost

The single Oregon g6.2xlarge launched at 3:07:37 p.m. Pacific on December 9, 2026. EC2 recorded the termination request at 5:44:20 p.m., 2 hours 36 minutes 43 seconds after launch. By 5:51:21 p.m., EC2 reported termination and confirmed that the 220 GiB root volume was gone. The cutoff schedule was gone and Terraform reported four temporary resources destroyed. The checksummed S3 archive was retained.

At the verified Oregon Linux on-demand rate of $0.9776/hour, the 2 hours 43 minutes 44 seconds from launch through cleanup verification bound instance compute at **$2.67**. EBS, public IPv4 and retained S3 storage are additional charges.
