# Phase 23 · What survives continuous batching?

**Even with a full cache hit, the first token still arrived late. One misplaced request still disrupted later requests. The busy fallback penalty disappeared.** All three conclusions apply to this model, memory budget and arrival pattern.

[Registered tests](../../plans/phase23-batching.md) · [Replay](../../docs/phase23-batching.md) · [Matched counts](serial.csv) · [Provenance and teardown](provenance.json)

![Matched FIFO and batched results for protected returns, cyclic routing and failover after a refusal](batching.png)

The pair ran independent Qwen3-4B-Instruct-2507 BF16 replicas on two same-zone Oregon L4s. We removed the client lock that admitted one request at a time per worker. Phases 15 and 19 already allowed eight sequences on the server. Phase 17A also needed its server limit raised from one to eight. All batched trials used chunked prefill at 2,048 tokens per step, eager execution and 64-token blocks. We kept the earlier KV allocations. The historical controls were measured in separate deployments.

## A · Residency confirmed

**After a 48K burst, the GPU hold and scheduled refresh each preserved all nine prefixes, yet both missed all nine five-second first-token deadlines under FIFO and under batching.**

The first return arrived at 19 s, the follow-up 250 ms later. The table pools three prefix lengths and three seeds. Queue time is the interval from engine admission to first scheduling. First-token time starts at the scheduled client release. Subtracting the two medians would not give a median service time.

| Policy | Full first hit | First token by 5 s | Median scheduler wait | Median first token | Follow-up correct on time |
|---|---:|---:|---:|---:|---:|
| Native | 0/9 | 1/9 | 4.29 s | 5.70 s | 2/9 |
| GPU hold | 9/9 | 0/9 | 4.38 s | 5.22 s | 6/9 |
| Refresh | 9/9 | 0/9 | 5.66 s | 6.15 s | 0/9 |
| Cache off | 0/9 | 0/9 | 4.44 s | 6.21 s | 0/9 |

The sole native success beat five seconds by about 4 ms. The [serial hold's 5.20 s wait](../2026-12-13-l4-residency/report.md) was measured before client dispatch. Here the median client delay for that first return was under 1 ms with every policy. The engine queued most of the delay. Every group recorded overlapping scheduling. [Per-request timings](residency.csv) · [First-return decision](first_returns.csv)

The trial held an extra reference to each complete hashed hot block, checked its hash and reference count after drain, released it once, recovered all 512 usable blocks and verified a cold read. This used the isolated vLLM block pool. The installed MP connector lacked the old pin API. Refresh issued three additional synthetic requests per group. They consumed time without earning credit.

| Policy | Synthetic correct on time | Correct/s | Public valid on time | Valid/s |
|---|---:|---:|---:|---:|
| Native | 102/135 | 0.455 | 24/81 | 0.205 |
| GPU hold | 105/135 | 0.479 | 22/81 | 0.195 |
| Refresh | 99/135 | 0.435 | 22/81 | 0.184 |
| Cache off | 99/135 | 0.417 | 18/81 | 0.128 |

Only the synthetic hold passed the [paired delivery test](protection.csv). It gained a median 2.22 percentage points and 0.027 timely answers/s without losing unrelated wins. Neither intervention passed on the [Mooncake FAST’25 window](../../docs/phase17a-residency.md). Each lost two unrelated timely responses there. Its transformed prompts test stream validity. Synthetic requests also require the access letter.

## B · Cascade confirmed, smaller loss

**One wrong placement per cyclic repeat cut timely answers from 768 to 584 under batching, compared with 229 under FIFO. A deadline guard delivered 762 in both runs.**

Each repeat primed 16 records per worker. The regular 1K offers had 150 ms deadlines. One intervention consumed time outside the 256-offer denominator per repeat. The delay control held new submissions on the affected worker for the measured cold trigger service, without writing the prefix. The spare control added one 1K record per worker.

| Remaining-work policy unless marked | Timely / 768 | Timely/s | Computed prefill tokens | Scheduler wait p95 |
|---|---:|---:|---:|---:|
| Cyclic, clean | 768 | 14.116 | 24,768 | 0.30 ms |
| Cyclic, wrong placement | 584 | 10.735 | 115,072 | 585.36 ms |
| Cyclic, matched delay | 762 | 14.006 | 25,152 | 0.30 ms |
| Cyclic, guard after wrong placement | 762 | 14.005 | 27,936 | 0.30 ms |
| Cyclic, spare after wrong placement | 762 | 13.996 | 25,536 | 0.30 ms |
| Shuffled, wrong placement | 746 | 13.712 | 35,456 | 0.31 ms |

The misplaced cyclic repeats delivered 198, 190 and 196. Each scheduled up to six sequences in one iteration. Across load sweeps three and four they computed 31,680 tokens and delivered 106/192. The clean and delay controls each computed 6,144 and delivered 192/192. With spare space the corresponding figures were 6,272 and 192/192. Partial hits accounted for all 92 incomplete hits in those two tight-cache sweeps.

Remaining work and fixed ownership passed the sustained-loss test in all three cyclic repeats. No shuffled policy passed. The guard rejected three offers, included in 768. It scheduled overlapping work in just one of the three cyclic intervention repeats. The clean and spare cyclic remaining-work controls never needed concurrent scheduling. Those runs establish control performance with batching enabled. They cannot establish an effect of concurrent execution alone.

[Pooled routing, submission delay and queue time](routing_pooled.csv) · [Repeats and trigger service](routing.csv) · [Individual sweeps](sweeps.csv) · [Decision rules](feedback.csv)

## C · Failover claim weakened

**With five requests ahead, batching let waiting and an idle cold fallback each deliver 18/18 targets. A busy cold 8K fallback rose from 0/9 to 9/9 and preserved all 180 existing answers, up from 45.**

The [original 0/18 and 270 other late answers](../2026-12-13-l4-failover/report.md) pooled one and five ahead. The matching five-ahead comparison lost 135. With batching, waiting after the one-second retry guidance also recovered all nine busy 8K targets. The table pools the three matched repeats of local saturation, a pre-submission 429 and a pre-submission 503 for that busy 8K comparison. The four fallback blockers and two unrelated sweeps count as existing traffic.

| Policy | Target / 9 | Existing / 180 | All timely / 252 | Timely/s | Median target first token |
|---|---:|---:|---:|---:|---:|
| Reject | 0 | 180 | 243 | 6.433 | — |
| Wait | 9 | 180 | 252 | 6.671 | 1,137 ms |
| Warm fallback | 9 | 180 | 252 | 6.671 | 145 ms |
| Cold fallback | 9 | 180 | 252 | 6.671 | 1,661 ms |

The warm path shortened the wait. Neither redirection policy improved the timely count over waiting in any matched refusal setting. Across both lengths and both fallback loads, wait, warm and cold each delivered 36/36 targets and 648/648 existing answers. Healthy controls delivered 1,248/1,248. Every standard refusal group had overlapping work. The synthetic admission boundary could prove zero prior submission. A remote HTTP error cannot supply that proof.

**Sustained arrivals.** With 32 more arrivals at 125 ms intervals on the busy fallback, wait, warm and cold each delivered 6/6 targets and 312/312 existing answers across 429 and 503. Overall rates were 14.035, 14.000 and 14.031 timely answers/s. These results cover the tested load and do not establish spare capacity at higher rates. [Faults and repeats](failover.csv) · [Paired differences](comparisons.csv) · [Original service classes](classes.csv)

**Loss after the first token.** The independent client signaled after token one. The host killed the primary serving container and verified exit. The client received one, two and two tokens before an explicit HTTP transport error in all three trials. Median error time was 229 ms after scheduled release, 173 ms after the first token. There was no completion marker, fabricated success or second POST. All three met the registered clean-error definition. The interrupted groups delivered 48/51 versus 51/51 intact. All 48 unrelated answers remained timely. The five observed partial tokens earned no credit. Final GPU counters on the dead primary are unavailable. These are client observations, and the production gateway remains single-attempt. [Loss ledger](loss.csv)

## Accounting

The [class and repeat ledger](costs.csv) covers 44,262 logical offers across 414 groups. The 30 internal refreshes and 144 routing interventions stay out of that denominator. Every redirect, refusal, failed stream and guard rejection counts once. Use one client clock through drain per group. Rates divide summed wins by summed time. Pooled tails use individual events, with separate rows for repeat tails. The [worker audit](workers.csv) reconciles usage with counters and the scheduler journal, preserving priming separately. All 777 worker intervals with final counters recorded zero preemptions. Three interrupted primaries lack final counts.

The [cost analysis](../2026-12-14-cost/report.md) charges both reserved workers through drain, including the idle peer during residency. The deployment bound in [provenance](provenance.json) also includes setup and teardown. Private inputs, logs and invocation records remain outside the repository.
