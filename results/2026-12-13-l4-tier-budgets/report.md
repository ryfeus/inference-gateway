# Phase 20 · Can separate prefill budgets improve both tiers?

[Registered trial](../../plans/phase20-tier-budgets.md#frozen-trial) · [Replay](../../docs/phase20-tier-budgets.md) · [Provenance and teardown](provenance.json)

**Keep 2,048 tokens per iteration on both replicas for this workload.** With shared priority, that setting delivered 219 of 246 streams on time at 0.531/s, the highest count and rate across the three traffic mixes. A 512-token interactive budget and a 4,096-token batch budget shortened some pauses, but never increased the number of timely batch completions.

On dedicated pools with balanced traffic, the split reduced the ongoing streams’ p95 gap from **318 to 126 ms**. Both settings already delivered all 18 batch jobs on time. When the batch burst grew to 24 jobs per repeat, both settings delivered only 45 of 72 batch jobs on time. Letting the second tier borrow capacity recovered nine more at either budget.

![Equal and split budgets compared on ongoing token gaps, timely batch completions and total useful throughput across three mixes and four placement rules](budgets.png)

## What changed with the budget?

Two Oregon NVIDIA L4s ran the same BF16 Qwen3-4B model with eight sequence slots each. Each comparison kept the same routing rule, cache size, arrivals and prompts. All 984 matched offers went to the same host under both budgets, including the adaptive runs.

A win required a lower ongoing p95 gap, more timely batch completions and a higher timely batch rate, with no loss of timely routing or interactive answers. At least two of three repeats had to pass together. **Zero of 36 paired repeats passed**, covering 12 combinations of policy and mix. The equal control already met every batch deadline in 30 repeats. The split tied in 27 of those and lost in three. In the six repeats where the control had room to improve, the split tied each time. [Paired differences](comparisons.csv)

| Placement | Budget | Routing / 48 | Interactive / 84 | Background / 57 | Offline / 57 | All timely / 246 | Timely/s | Idle time |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Shared FCFS | Equal | 11 | 69 | 57 | 57 | 194 | 0.471 | 15.1% |
| Shared FCFS | Split | 6 | 69 | 57 | 57 | 189 | 0.452 | 13.6% |
| Shared priority | Equal | **30** | 75 | 57 | 57 | **219** | **0.531** | 15.3% |
| Shared priority | Split | 27 | 75 | 53 | 57 | 212 | 0.508 | 12.5% |
| Dedicated | Equal | 27 | 66 | 39 | 48 | 180 | 0.351 | 34.5% |
| Dedicated | Split | 24 | 65 | 39 | 48 | 176 | 0.330 | 35.0% |
| Adaptive | Equal | 28 | **78** | 45 | 51 | 202 | 0.468 | 22.8% |
| Adaptive | Split | 23 | **78** | 45 | 51 | 197 | 0.437 | 23.5% |

Rates divide total timely deliveries by summed time through drain across all nine runs per row. Idle time is the fraction of both workers’ combined time with no open request. The [worker table](workers.csv) also records sampled GPU utilization. All eight rows used the same two GPUs. Split budgets change the token limits inside each iteration. Their sum is 4,608 versus 4,096 under equal budgets.

## Fewer long stalls can still raise p95

Four interactive streams were decoding when the batch burst began. Each had already delivered a first token. The observation window ends when the last request in the initial batch and latency waves receives a first token. With heavy batch traffic all four streams finished before that point. Only actual gaps count. Each gap column shows the median of three repeat-level statistics. Completion p95 pools individual jobs.

| Batch-heavy mix | Ongoing p95 gap | Worst gap | Timely batch / 72 | Timely batch/s | Batch completion p95 |
|---|---:|---:|---:|---:|---:|
| Dedicated, equal | 42 ms | 361 ms | 45 | 0.196 | 71.31 s |
| Dedicated, split | 119 ms | 131 ms | 45 | 0.192 | 73.29 s |
| Shared priority, equal | 433 ms | 523 ms | 72 | 0.453 | 50.75 s |
| Shared priority, split | 181 ms | 964 ms | 68 | 0.423 | 51.34 s |

On the dedicated interactive worker, the number of scheduling iterations that combined prompt processing and decode rose from 30 to 111. With equal budgets, 96 of 4,205 ongoing gaps exceeded 100 ms, all above 200 ms. With the split, 368 of 4,219 exceeded 100 ms and none exceeded 200 ms. Shorter pauses became frequent enough to move p95. These thresholds are descriptive checks added after the run. [Repeat-level gaps and counts](groups.csv)

Shared priority showed the opposite pattern. Its p95 gap fell, yet 60 ongoing gaps exceeded 800 ms with split budgets versus zero with equal budgets. Background jobs missed four first-token deadlines. Of the 96 offers in this mix, six waited over 30 seconds with equal budgets and ten with the split. Offline jobs could still meet their 45-second first-token limit after a 30-second wait.

For new arrivals under shared priority in that mix, pooled p95 time from release to token one increased from 39.39 to 40.60 seconds and time to token two from 39.83 to 41.55 seconds. The p95 gap from token one to two rose from 423 to 967 ms. Each percentile comes from its own observations. [Class tails, rates and starvation](delivery.csv) · [Individual requests](requests.csv)

## When borrowing helped

At 24 seconds, 18 new routing and interactive requests reversed the load. With equal budgets, adaptive routing borrowed six placements on the batch worker in that second wave per repeat. It delivered **30/54** second-wave streams on time versus **15/54** with dedicated pools. Combined idle time over the entire reversal trace fell from 36.8% to 12.6%. Both policies still delivered all 24 batch jobs on time.

![Outstanding requests on each host during the second repeat of the reversal with split budgets](reversal.png)

The same borrowing rule helped with split budgets, reaching 27/54 versus 11/54. In the full reversal trace, adaptive routing delivered 78/102 at 0.490/s with equal budgets and 75/102 at 0.422/s with split budgets. The split reduced the ongoing p95 gap from 317 to 132 ms in the first wave. Those gaps describe a different part of the trace than the later queue.

## Scope and audit

- The 72 groups contained 1,968 fixed-length synthetic generations. All finished with complete usage and separate token events. The [class deadlines](../../experiments/overload.json) run from scheduled release through the first token and completion. These scores measure structurally valid streams. The prompts carry no semantic ground truth.
- Shared policies alternated hosts by offer index. The alternating class order put all new routing and background traffic on the first host and new interactive and offline traffic on the second. This couples class to budget in the shared split control. Only dedicated placement strictly assigns tier budgets. A follow-up could reverse the host order and vary burst size near the batch deadline.
- Both engines computed 12,533,760 scored prompt tokens and produced 319,488 output tokens in total, with zero cache hits and zero preemptions. The [24 scheduler logs](schedules.csv) covered 66,850 iterations including probes. Each omitted the final two decode positions of an unscored end probe. All measured positions reconciled to stream usage and independent counters.
- The first engines took 115 and 118 seconds to become ready. Subsequent transitions from the previous completion marker to readiness took 29–33 seconds per host, median 32. No engine was reconfigured during a measured group. These [startup times](startup.csv) exclude initial image and model downloads.

## Cost and cleanup

Both private archives passed all 138 file checksums. Rebuilding the seven tables and two figures produced byte-identical files. Terraform removed all nine trial resources. AWS confirmed termination of both Oregon `g6.2xlarge` instances and removal of their disks, temporary security group, schedules and timer policies. The [cleanup record](provenance.json) covers 1 hour 37 minutes 45 seconds from launch through verification. Compute, disks and IPv4 for both workers cost an estimated **$3.28**, within the $8.06 four-hour estimate. Retained private archives are billed separately.
