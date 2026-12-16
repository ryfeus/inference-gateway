# When the fastest placement makes the next request slower

**Keep prefix affinity when it works. Add a deadline guard if requests can move between full caches.** A remaining-work estimate picked the faster host on all 72 isolated probes. It also met every deadline on the hotspot trace. But on one cyclic workload, one bad placement set off enough evictions to drop correct on-time delivery from 768 to 229. A guard recovered 762 while rejecting three offers. One spare record per host also recovered 762, with no rejections.

[Main findings](../README.md) · [Decision rules set before launch](../../plans/phase15-routing.md) · [Replay](../../docs/phase15-routing.md) · [Provenance](provenance.json)

## How long should a request wait for a warm host?

A queue length hides both the work ahead and the work saved by a cache hit. We timed cold and warm service on each worker, then froze those estimates. The router added the running request's estimated residual, queued service and the new request's predicted service. Only completed requests updated its cache model.

For each row below, the target went to both hosts 10 ms after a cold blocker started on the warm host. The cold host was idle. Times are medians in ms from scheduled release, across both host assignments and three repeats. Each entry shows **warm / cold**. Both options produced the correct label on all 72 pairs.

| Reusable tokens | Both idle | 512 ahead | 2,048 ahead | 6,144 ahead |
|---|---:|---:|---:|---:|
| 1,024 | **45** / 160 | **131** / 159 | 378 / **160** | 1,135 / **160** |
| 4,096 | **48** / 687 | **132** / 685 | **381** / 686 | 1,134 / **686** |
| 8,192 | **55** / 1,531 | **141** / 1,535 | **390** / 1,535 | **1,146** / 1,537 |

At 2,048 tokens already ahead, the 1K target should move and the 4K target should wait. Always choosing the warm host added 136.68 ms on average over the faster option. Fewest outstanding added 409.35 ms. Remaining work added 0 ms. It passed both the 50% regret reduction and 90% accuracy gates. The closest pair was 27 ms apart. This grid says little about borderline predictions. [Paired probes](probes.csv)

## Does this help actual traffic?

On the independent hotspot replay each offer went to one host. The hot side flipped halfway through eight waves of 12 requests. Deadlines were 150 ms for 1K and 500 ms for 4K. Rates pool three repeats including final drain. Latency is the median of the three repeat p95s.

| Policy | Correct on time by repeat | Total / 288 | Correct on time/s | Misses | p95 ms |
|---|---|---:|---:|---:|---:|
| Round robin | 84, 87, 84 | 255 | 8.19 | 12 | 622.4 |
| Fewest outstanding | 94, 90, 90 | 274 | 8.80 | 10 | 160.8 |
| Fixed owner | 96, 96, 96 | 288 | 9.25 | 0 | 50.1 |
| Remaining work | 96, 96, 96 | 288 | 9.25 | 0 | 49.7 |

Remaining work beat fewest outstanding on both metrics in all three repeats. Fixed ownership did as well here. The test provides no evidence of an incremental throughput gain over fixed ownership. [Per-run results](groups.csv)

## One wrong placement can keep creating misses

Each host held sixteen 1K records. We replayed 256 scheduled offers per repeat, including baseline and recovery. After baseline we inserted a single extra request, sent to its owner or deliberately misplaced. A third control occupied the same worker for the measured miss duration without modifying its cache. The trigger took time but contributed no scored response. Regular demand stayed fixed. There were no retries.

![Cache misses continue through the burst under remaining-work routing. The guard keeps delivery near 100 percent.](cascade.png)

| Cyclic order | Correct by 150 ms / 768 | Per second | Follow-on misses | Rejected | Median repeat p95 queue, ms |
|---|---:|---:|---:|---:|---:|
| Remaining work, clean | 768 | 14.12 | 0 | 0 | 2.5 |
| Remaining work, delay only | 762 | 14.01 | 0 | 0 | 2.4 |
| Remaining work, misplaced | 229 | 4.21 | 356 | 0 | 2,264 |
| Same, one spare record | 762 | 13.99 | 0 | 0 | 2.7 |
| Same, deadline guard at capacity | 762 | 14.01 | 3 | 3 | 2.7 |
| Fixed owner, misplaced | 599 | 11.01 | 48 | 0 | 1,250 |
| Fewest outstanding, misplaced | 179 | 3.28 | 416 | 0 | 2,562 |

**Sustained feedback passed only for remaining work in cyclic order, in all three repeats.** Misplacement displaced useful blocks. The queue grew, so the router began paying for more cold placements. At load sweeps three and four it computed 68,608 and 71,680 prompt tokens, versus 3,072 per sweep in each control. It delivered 0/96 on time in each sweep. Across the full trace 5,744 full blocks turned over including the triggers. Adding space for one more record removed all excess work. After demand slowed, delivery recovered through 1, 24 and 87 of 96. [Sweeps](sweeps.csv) · [Per-policy tests](feedback.csv)

- **Backlog alone can look similar.** Under fixed ownership all 48 misses occurred in the first post-trigger sweep. Only 48/96 met the next sweep's deadline even though all 96 hit.
- **The guard limits the chain.** It rejects a request when the predicted best host is busy and already too late. Idle hosts can still refill. Scores include every rejection. Guarded delivery was 254/256 each time versus 83, 70 and 76 without it.
- **A weak baseline matters.** Fewest outstanding already had 100 misses with clean cyclic placement and 172 with delay alone. Its worse absolute result did not pass the causal test.
- **Order matters.** With shuffled accesses, remaining work delivered 687/768 after misplacement, fixed ownership 741 and the guard 740 with seven rejections. No policy met the sustained-feedback rule there.

## Scope and audit

Two same-zone Oregon L4s, one FIFO per worker, pinned BF16 Qwen3-4B on eager vLLM 0.35.0, 64-token blocks, 2,048-token chunks, one generated label. The 258/274-block settings include a null block and a suffix block. Priming is separate. These are short serial services and synthetic access orders. Continuous batching, concurrent decode, heterogeneous workers and tenancy need their own tests.

All 37,988 accepted regular requests were correct. The other 28 of 38,016 offers were rejected. There were no partial hits or preemptions in scored groups. The maximum release lag was 2.92 ms. [Offer timings and digests](offers.csv.gz) include 144 interventions. Each [worker schedule](schedules.csv) matched the expected chunk sequence until the log ended one 32-token step short. The 43,906 logged steps account for 10,806,336 of 10,806,912 expected tokens. Final request usage and independent engine counters reconcile the remaining 576. Those last steps lack direct iteration logs. The reducer checks every reported chunk and exposes each gap.
