# Phase 9C · Realistic agent trace replay on one NVIDIA L4

With four agents arriving together and an initially empty cache, full-context Qwen3.5 with prefix caching returned 42/48 handoff decisions and 40/48 verification decisions correctly and on time. Within Decider, registration paid off for the two shared handoff states. Native joint calls were the faster cold path for the 12 changing verification states. These measurements cover eight constructed held-out agents with 48 distinct labeled decisions.

## Four-agent burst, cold application caches

| Decision path | Handoff /s | Handoff on time | Verification /s | Verification on time |
| --- | ---: | ---: | ---: | ---: |
| Decider, fresh singles | 1.95 | 14/48 | 2.92 | 20/48 |
| Decider, joint pairs | 6.02 | 28/48 | 7.23 | 34/48 |
| Decider, registered singles | 12.34 | 36/48 | 4.38 | 25/48 |
| Qwen3.5, prefix off | 1.45 | 12/48 | 2.05 | 16/48 |
| Qwen3.5, prefix on | 14.95 | 42/48 | 14.70 | 40/48 |
| Qwen3.5, latest only, prefix on | 17.33 | 34/48 | 15.74 | 30/48 |
| CLM-8B, fresh candidates | 0.10 | 2/48 | 0.10 | 2/48 |
| CLM-8B, cached candidates | 0.13 | 2/48 | 0.13 | 2/48 |

Rates use correct on-time decisions per elapsed second. Counts divide by all offers in two repeats. Across the held-out matrix, 2,944 offers completed, 128 were withdrawn (16 after dispatch), 0 were rejected and 0 failed. [Serial, burst, cold and warm results with cost and p95](policies.csv)

![Cold and warm correct on-time throughput and attainment across eight decision paths](trace-replay.png)

## Where registration paid for itself

Each cold handoff burst registered two exact state texts (32.3 MiB together). Each text served 11 or 12 dispatched decisions in the cohort. In all eight matched agent/repeat comparisons, registration pulled ahead of fresh individual calls by the fourth offered decision and stayed ahead through the sixth. The median saving at the end of the trace was 1.75 s. Against joint calls, all eight also finished ahead, with a median saving of 0.68 s.

A cold verification burst needed 12 states (205.5 MiB), each used for only one or two dispatched decisions. Registration still beat fresh singles by the sixth offer in all eight comparisons, saving a median 0.28 s. Native joint calls finished sooner in all eight, by a median 0.72 s. Retaining those exact 12 states for an immediate repeat reversed the comparison. Warm registration then beat joint calls by a median 0.97 s. This warm result assumes an identical observation history recurs within cache lifetime.

The crossover uses elapsed time from each agent's root arrival to each pair’s drain. A crossover must hold at every later observed boundary through six offers. These timings include competing agents and already-submitted work that a caller withdrew. They describe the complete serving policy under this arrival pattern. [Paired crossover by trace and repeat](crossover.csv)

In the two cold burst repeats, the median interval between dispatches using the same registered state was 79 ms for handoffs and 580–594 ms for verification. A handoff reuse had at most two intervening dispatched offers. Verification reached five or six. The registry coalesced two simultaneous requests for handoff registrations per repeat. For Phase 8.6, use these measured working sets and intervals as the first scheduling controls. Keeping a frequently reused handoff policy resident is worthwhile here. For a new verification state with two questions already eligible, send the joint pair. In particular, keep the independent acceptance conditions with completion and next-action questions.

## Context and choice stability

The prefix-cached Qwen3.5 full-history arm reused 145,152 of 194,852 prompt tokens across cold cohorts (74.5%) and 158,976 of 194,852 on warm repeats (81.6%). An empty cache at cohort entry still permits reuse between its decisions. Both the prefix-off full-history control and the latest-only arm recorded zero cached tokens. Across 368 matched completed full-history decisions, enabling prefix caching changed one choice. The largest absolute candidate-probability difference was 0.0627. The corresponding Decider joint and registered comparisons each preserved all 368 choices, with maximum differences of 0.0119 and 0.0106. [Matched probability comparisons](paired.csv)

In cold bursts the latest-only arm delivered 17.33 correct on-time decisions/s on handoffs and 15.74/s on verification, but only 34/48 and 30/48 offers succeeded. Full context delivered 14.95/s and 14.70/s with 42/48 and 40/48 successes. The shorter prompt drains the workload sooner, so throughput alone favors the arm that completes fewer offers correctly. On `locale`, `columns` and `retention`, full context kept the final decision blocked. With only the last receipt, Qwen marked each task done in the first cold burst. Those receipts confirmed the artifact while omitting the approval, reconciliation or classification requirement. [Per-offer choices and evidence retention](decisions.csv)

Under the cold burst, full-context Qwen3.5 completed all 16 skill decisions, all 16 tool choices, all 16 escalations and all 16 completion checks correctly and on time across both workloads. Retrieval routing reached only 4/16, including four scheduled withdrawals in its denominator. For the next scheduling experiment, measure whether a co-eligible retrieval request can meet its 500 ms target when it can start alongside the skill decision. [Outcomes by operation](operations.csv)

## Candidate reuse

The CLM candidate arena served 1,264 action-vector hits and performed 208 action projections in the held-out cached arm. Its largest occupied action-vector payload was 53,248 bytes. Every question still encoded state. In serial cold handoffs, candidate reuse raised correct on-time delivery from 8/48 to 13/48. Under a four-agent burst, the serialized client delivered only 2/48 correct on time on each workload in both CLM modes. Fresh and cached candidates changed 0 of 368 matched completed choices. The largest absolute candidate-probability difference was 1.33e-06. [Native counters by cohort](cohorts.csv) · [Paired choices](paired.csv)

## What the traces represent

Two constructed workloads follow an agent from task assignment through evidence gathering to a completion decision. The handoff workload draws on task-routing and operator-handoff patterns. Its two immutable state texts can be shared across agents. Task observations travel with each question. The verification workload draws on artifact checks and offline agent evaluation. It carries the current facts in state and materializes a new state when an observation changes. All text, labels, arrivals and histories were authored for this study. The split holds out task instances from development. Both splits use the same six operation families and catalog schema. [Versioned fixture](../../experiments/agent-replay-v1.json) · [Trace shapes](trace-shapes.csv)

Each held-out workload has four agents. Two histories contain two background items and two contain 88. Each agent makes six decisions in three dependent pairs. The four burst roots arrive at 0, 0, 25 and 80 ms. A pair becomes eligible only after its trace release time and completion of all previously dispatched work for that agent. The serial control starts the next agent after the last drains. Both singles in a pair share an eligibility timestamp, so the second pays for waiting behind its sibling. Native joint inference can dispatch both together. Withdrawals expire 15 ms after eligibility. A request already in flight drains before its dependent pair can start. All arms see the same subsequent observations, regardless of which action a model selects. The root arrivals are open-loop and the agent stages are closed-loop. Outcome labels apply to the recorded decision points.

Across the eight held-out traces, the event log has 24 initial appends and 16 subsequent mutations. Eight later mutations edit the current status, four append a receipt and four prepend one. Four agents switch catalog revision after the first pair. The two revisions reword selected candidate descriptions. Two questions accept a documented alternative and two illustrative choices disagree with the accepted labels. Only evidence visible at the decision is passed to the model. In particular, a later receipt can confirm a schema check while leaving an earlier reconciliation requirement outstanding.

## Scoring and timing

Each arm ran one development trace per workload before its held-out matrix. Each held-out cell comprises two repeats of four agents and contains 48 offers. Each cold cohort starts with empty reusable application state. Its immediately repeated warm cohort retains that state. The native and generative endpoints run on the same host as the replay client. CLM serializes its local embedding/readout client and charges queue time to the caller. The full-history arms use the same decision content. The Qwen3.5 ablation keeps only the latest mutation group and drops background history.

Correct means the returned action is gold or an explicitly accepted alternative. Skill, retrieval and tool decisions have 500 ms from eligibility. Escalation, completion and next action have 1,000 ms. Goodput divides correct on-time completions by the sum of measured cohort durations. Attainment divides that same count by every offered decision. Accuracy and p95 latency use completed responses. The cohort clock includes prompt construction, registration, waiting, inference, withdrawals and in-flight drain. Cache cleanup and server startup are outside that clock. The policy table also gives a rate that charges one measured server startup and client initialization to each cold cohort. For example, the measured Qwen3.5 launches took 274.6 s with prefix caching off and 127.5 s with it on. They occurred sequentially on the same host, so filesystem warmth and initialization order can affect those observations. This startup-adjusted rate amortizes deployment time while retaining the original eligibility clocks. Model downloads and image builds enter the lease cost. [Cohorts](cohorts.csv) · [Operation results](operations.csv) · [Per-offer records](decisions.csv)

## Cost and reproducibility

The Oregon worker ran for 35.6 minutes from launch to the EC2 termination request. Estimated compute was $0.58 at $0.9776/hour, excluding disk, IPv4 and retained storage. Termination, root-volume deletion and cutoff removal were verified 42.5 minutes after launch. Four private archives and their source snapshots were restored and checked against their SHA-256 manifests. Source commit `80691c3aac8c` pins the staged replay. [Run procedure](../../docs/replay.md#phase-9c-realistic-agent-trace-replay) · [Model pins, archive digests and lifecycle](provenance.json)
