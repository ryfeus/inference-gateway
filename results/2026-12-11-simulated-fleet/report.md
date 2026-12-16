# Phase 12 · Simulated placement across L4 workers

**Keep generation together and test decision-state reuse before separating workers.** On the base four-worker simulation, priority routing met both deadlines on **106/108 generations**. The best fixed prefill/decode split met 78. Two state encoders and two question workers delivered **790/1,152 correct decisions on time**, versus 753 with priority on shared workers. Giving every decision a new state reversed that comparison, 176 versus 296.

All fleet outcomes below are **simulations** calibrated on single-L4 measurements. No new GPU ran. The model underestimated p95 decision latency on all four held-out ramps. Use these results to choose experiments. A production deadline guarantee would need better tail validation.

[Experiment contract](../../plans/phase12-fleet.md) · [Reproduction and assumptions](../../docs/phase12-simulation.md) · [Provenance](provenance.json) · [All policy comparisons](policies.csv)

![Simulated attainment for seven routing policies, effect of state reuse on the two-stage decision pipeline, and held-out validation errors](simulated-fleet.png)

## How closely did one simulated worker reproduce the lab?

The [predeclared split](../../plans/phase12-fleet.md) uses isolated probes, FCFS stream intervals, local tier measurements and registration and query controls. The fit excludes all Phase 5 runs and all Phase 8.6 ramps and blocking trials. Validation seeds the recorded working sets. Generation compares three unbounded ramps with 36 offers each. Decisions compare the two handoff and two verification FIFO ramps with 96 decisions and seven cold registrations each. The simulator also places an urgent request behind an uninterrupted 1K, 4K, 8K or 16K state encode.

| Holdout | Traces | Error statistic | Error | Worst trace | Limit |
|---|---:|---|---:|---:|---:|
| Generation goodput | 3 | Median absolute relative | 7.93% | 8.22% | 20% |
| Generation attainment | 3 | Mean absolute | 0.93 pp | 2.78 pp | 10 pp |
| Generation p95 completion | 3 | Median absolute relative | 11.89% | 14.18% | 20% |
| Decision goodput | 4 | Median absolute relative | 0.83% | 5.99% | 20% |
| Decision attainment | 4 | Mean absolute | 1.30 pp | 4.17 pp | 10 pp |
| Decision p95 completion | 4 | Median absolute relative | **50.28%** | **72.12%** | **20%** |
| Urgent behind encode | 8 | Median absolute relative | 3.49% | 5.60% | 20% |

The simulated handoff p95 was 242 ms against 825 and 868 ms measured. Verification was 241 ms against 342 and 343 ms. Even the completed subset can differ when queue expiry or batching changes. A coarse length proxy, deterministic service times and the simplified queue model omit variability around the deadline. The model gave each identical repeat the same prediction. The original error remains in the [per-trace comparisons](holdouts.csv) and [error distributions](validation.csv). No post-holdout fitting was used.

## Simulated routing on four workers

Each policy starts with empty caches and identical open-loop arrivals. The [Phase 5](../2026-12-10-l4-overload/report.md) trace runs at three times its original arrival rate. One generation must meet both its class first-token and completion limits. Four overlapping [Phase 8.6](../2026-12-11-l4-decision-scheduling/report.md) groups contribute 384 decisions and 28 extra cold registrations per ordering. They reuse 48 distinct labeled cases. Each decision inherits its [Phase 9C](../2026-12-11-l4-trace-replay/report.md) fresh full-pass correctness and its original 500 or 1,000 ms target. Rejections, timeouts, withdrawals and missed targets remain in the denominator. Each track runs separately here.

Counts sum three paired orderings. Rates and Jain fairness across class attainment are medians. Each rate includes the full arrival window and drain. Useful tokens count only generations meeting both deadlines. The columns use different units and targets.

| Placement | Generation wins / 108 | Wins/min | Useful tokens/s | Generation Jain | Decision wins / 1,152 | Wins/s | Decision Jain |
|---|---:|---:|---:|---:|---:|---:|---:|
| Round robin | 90 | 6.64 | 85.53 | 0.953 | 632 | 18.71 | 0.939 |
| Fewest outstanding | 104 | 10.40 | 159.20 | 0.990 | 609 | 18.53 | 0.929 |
| Least estimated work | 101 | 9.62 | 145.35 | 0.990 | 617 | 18.80 | 0.942 |
| Cache first | 99 | 9.33 | 142.75 | 0.990 | 715 | 21.13 | 0.969 |
| Priority | **106** | 10.36 | 154.69 | 1.000 | **753** | 22.47 | 0.986 |
| Predicted completion | 101 | 9.62 | 145.35 | 0.990 | 674 | 19.60 | 0.944 |
| Predicted with replicas | 100 | 9.62 | 145.35 | 0.990 | 710 | 21.13 | 0.967 |

**The metric changes the generation ranking.** Priority delivered two more timely completions. Fewest outstanding drained the work slightly faster and delivered more useful tokens/s. Their ranges overlapped at 9.96–10.43 and 10.11–10.99 useful completions/min. These ranges describe the three orderings. They are too small a sample for confidence intervals. With shared prefixes on every visit, fewest outstanding reached 108/108 and cache first reached 94/108. Halving the KV budget dropped priority to 66/108 and cache first to 73/108.

**Extra copies had mixed value.** In generation, four opportunistic copies transferred 3,600 MiB per base trace for one fewer pooled win than predicted routing. In decisions, a median 22 replicas transferred 476 MiB and added 36 wins. Sharing matching states across groups reduced this gain to a two-win loss (749 versus 751). Under double decision load the same replica policy delivered 541/1,152, compared with 534 for predicted completion. [Individual repeats and coverage](runs.csv) · [Class breakdown](classes.csv) · [Worker utilization, stage times and cache pressure](workers.csv)

## Simulated stage and class allocations

All stage and strict class pools use predicted routing within each eligible pool. The matched unsplit control is predicted completion. Priority is the strongest pooled routing control by base-case attainment.

| First stage + second stage | Prefill + decode wins / 108 | State + question wins / 1,152 | Urgent decisions / 576 | Regular decisions / 576 |
|---|---:|---:|---:|---:|
| 1 + 3 | 78 | 768 | 297 | 471 |
| 2 + 2 | 56 | 790 | 342 | 448 |
| 3 + 1 | 27 | 569 | 273 | 296 |
| Shared, predicted | 101 | 674 | 263 | 411 |
| Shared, priority | 106 | 753 | 330 | 423 |

The two-encoder split produced 268, 250 and 272 correct decisions on time versus 252, 251 and 250 for shared priority. It completed 872 decisions and rejected 97. Another 105 expired in the queue, 47 were withdrawn and 31 timed out. Both policies completed 83 of 84 cold registrations. The split increased median correct delivery from 22.47 to 23.99/s. A 37-win gain over priority amounts to 3.2 percentage points and remains sensitive to the latency error.

| Assumption, one change at a time | Priority / 1,152 | Two encoders / 1,152 |
|---|---:|---:|
| Unique state per query | 296 | 176 |
| Matching states shared between groups | 793 | 876 |
| Double arrival rate | 526 | 668 |
| Half cache capacity | 737 | 755 |
| No host cache | 723 | 810 |
| 20% shorter service | 794 | 848 |
| 20% longer service | 662 | 752 |

The simulated 25 Gbit/s link moved 45.56 GiB per generation trace across stages, compared with a median 680 MiB per decision trace for two encoders. At 5, 25 and 100 Gbit/s, one prefill worker and three decoders met 66, 78 and 78 generation targets. Two encoders and two question workers met 779, 790 and 777 decision targets. Changes in arrival order and batching can outweigh transfer time. The model assumes one serialized link with 0.25 ms fixed delay and no buffer limit.

Strictly reserving one, two or three workers for routing and interactive generation produced 103, 86 and 65 total wins. Two workers met all 54 high-priority targets but left only 32 timely background and offline completions. Reserving three workers for urgent decisions raised urgent wins to 408/576 and reduced regular wins to 139/576. The even split delivered 330 and 320. A high fairness index alone says little about total service.

## Simulated model placement and cost

In a mixed trace, decision groups repeat every 12 s for ten cycles while one generation ramp runs. Each result covers 108 generations and 11,520 decisions across three repeats. Both tracks share the same final drain time.

| Worker placement | On-time generations | Correct on-time decisions |
|---|---:|---:|
| 1 generation + 3 decision | 16 | 7,102 |
| 2 generation + 2 decision | 37 | 5,803 |
| 3 generation + 1 decision | 79 | 3,228 |
| Flexible, zero switch delay | 40 | 1,229 |
| Flexible, 2 s per switch | 26 | 1,109 |
| Flexible, 20 s per switch | 33 | 1,169 |

The flexible policy starts with two of each model. It drains active work before switching, loses both local cache tiers and may place short queries behind long streams. Even with free switching, contention and discarded state remain. This experiment supports keeping separate pools for these traces. It leaves other switching policies open.

For an illustrative compute cost, each simulated worker costs the [Phase 10 reference rate](../2026-12-11-l4-sglang/provenance.json) of $0.9776/hour for the full scenario. Base priority generation cost a median $0.00629 per on-time request. Shared decision priority cost $0.0483 per thousand correct on-time decisions, compared with $0.0453 for two encoders and two question workers. These estimates exclude storage, network, startup, idle time outside the scenario and billing minima. They are separate from actual spending. No paid compute was provisioned for this phase.

The 738 simulated runs include 236,088 offers counting cold registrations. An independent audit reconciled every outcome, class, deadline and useful token count. A second run reproduced all six tables, the figure, provenance and compressed outcomes byte for byte. The private evidence includes 252 local MLflow comparisons. The highest-value follow-up is to explain the decision p95 miss on untouched scheduling traces before testing a physical split.
