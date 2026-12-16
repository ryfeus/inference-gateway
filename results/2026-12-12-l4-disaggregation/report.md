# Two L4s for inference · What happens after token one?

**Keep two complete replicas for this interactive workload.** Separating prefill from decode cut the p95 pause for ongoing streams from **458 to 35 ms** with FP8 KV. New callers got a first token 174 ms sooner, then waited **4.63 s** at p95 for token two. Round-robin replicas delivered the next token in **40 ms**. With FP8 the 32-token answers took **7.54 s** at p95 versus **2.99 s** on replicas.

**FP8 passed the original experiment. BF16 missed the useful throughput target.** The [contract](../../plans/phase14-disaggregation.md) measures pauses on *existing* streams and first tokens on *new* ones. It requires reporting the next gap but sets no bound on it. This distinction changes the serving recommendation without changing the score. For a service where active streams take priority and the initial pause is acceptable, the FP8 split merits testing on real requests.

[Main findings](../README.md) · [Procedure and CPU replay](../../docs/phase14-disaggregation.md) · [Acceptance](acceptance.csv) · [All 132 groups](runs.csv) · [1,152 offers](offers.csv) · [Classes](classes.csv) · [Provenance](provenance.json)

![Four arm comparisons. Both splits give ongoing streams shorter gaps. New arrivals pause for seconds after token one. Two complete replicas deliver more useful output.](split.png)

## The same two GPUs, four configurations

All trials used two same-zone Oregon g6.2xlarge instances, one NVIDIA L4 each. Each server ran Qwen3-4B-Instruct-2507 in vLLM 0.35.0 with BF16 weights, eager execution, 18,432 tokens of context, eight sequence slots, 16-token blocks, chunked prefill and prefix caching. A single client on the first host recorded all timings. Each configuration ran once per repeat in a rotating order, with fresh engines.

- **Round robin** alternated offers across complete replicas with a 2,048-token iteration budget.
- **Tuned replicas** used a 512-token budget, priority and placement by outstanding prompt plus requested output tokens. These changes were tested together.
- **Split BF16 and FP8** used a 2,048-token budget on one producer and one decoder. The producer returned token one with the KV lease. The client sent the prompt plus that token to the decoder to request the remaining output. The decoder loaded the state via NIXL over UCX TCP. The application clock includes both calls. FP8 changed KV precision and the attention backend from FlashAttention 2 to FlashInfer. It also doubled the reported KV capacity from 79,808 to 159,616 tokens per engine.

## The cold burst

Four 112-token prompts requested 256 outputs each. Once every stream delivered at least 24 tokens, four 8,208-token prompts arrived together, each requesting 32 outputs. These use the [Phase 3 barrier](../2026-12-09-l4-prefill/report.md) with fresh prefix caches at group start. The four arrivals share an 8,192-token prefix. In this trial their prefill workers reused it within the burst. Round robin and tuned each recorded 16,384 prefix hits across two workers. Each single producer recorded 24,576. These are unprimed starts with actual sharing.

The table gives medians of three repeat-level p95s. The existing-stream window ends when the last arrival receives token one. The arrival columns start at the barrier, except the gap from token one to token two. Each percentile is calculated separately from individual observations.

| Configuration | Existing gap | First token | Gap 1 → 2 | Second token | Completion |
|---|---:|---:|---:|---:|---:|
| Round robin | 458.2 ms | 1.721 s | 40.5 ms | 1.761 s | 2.991 s |
| Tuned replicas | 141.8 ms | 2.149 s | 40.5 ms | 2.176 s | 3.406 s |
| Split BF16 | 36.1 ms | 1.590 s | 11,294 ms | 12.904 s | 14.398 s |
| Split FP8 | 34.9 ms | 1.546 s | 4,632 ms | 6.201 s | 7.542 s |

Tuning the replicas reduced the existing gap by 69% while adding 428 ms to the first token. Splitting kept existing streams near the quiet p95 of 35 ms. The new caller's experience depends on the next delivery. With the producer's first token buffered until the next arrives, the measured time to token two describes when the client could show both.

### Tails, coverage and controls

| Configuration | Cold p95 by repeat, ms | Pooled p95, ms | Median p99, ms | Worst gap, ms | Single-token gaps | Pooled arrival p95 first, s |
|---|---|---:|---:|---:|---:|---:|
| Round robin | 458.2 / 456.8 / 460.1 | 465.9 | 472.7 | 474.1 | 104 | 1.733 |
| Tuned replicas | 141.8 / 142.7 / 139.8 | 142.0 | 143.4 | 147.6 | 246 | 2.162 |
| Split BF16 | 39.7 / 35.2 / 36.1 | 36.7 | 40.9 | 42.9 | 552 | 1.611 |
| Split FP8 | 34.9 / 34.9 / 35.0 | 34.9 | 35.4 | 36.1 | 544 | 1.571 |

All 12 existing streams per arm were still active at the end of the primary window. No coalesced gaps occurred in that window. As a supplementary check, extending the window through the last arrival's second token puts existing-stream median p95 at 455, 142, 78 and 44 ms respectively. All 12 BF16 incumbents had already finished by that later boundary. All 12 were still active for each other configuration.

Without existing streams, the split arrivals still paused for 9.91 s with BF16 and 4.85 s with FP8 at p95. Priming the shared prefix on all prefill-capable engines produced 32,768 prefix hits in every arm. The split still had to move the state to the decoder.

| Primed burst | Existing p95 gap | Arrival p95 first | Arrival p95 gap 1 → 2 | Arrival p95 completion |
|---|---:|---:|---:|---:|
| Round robin | 56.5 ms | 127 ms | 41 ms | 1.40 s |
| Tuned replicas | 56.6 ms | 127 ms | 41 ms | 1.40 s |
| Split BF16 | 43.2 ms | 133 ms | 10.40 s | 12.07 s |
| Split FP8 | 40.0 ms | 108 ms | 6.12 s | 7.53 s |

## What crossed the network

The four long arrivals alone moved **4,617 MiB BF16 or 2,308.5 MiB FP8** in each repeat. Including the four short prompts gives 4,680 or 2,340 MiB in both cold and primed groups. At these lengths that works out to 144 or 72 KiB per transferred prompt token. The isolated probes show how closely token two followed transfer time. Each cell reports the median of three one-request runs.

| Input / output | BF16 MiB | BF16 transfer / gap | FP8 MiB | FP8 transfer / gap |
|---|---:|---:|---:|---:|
| 512 / 256 | 72 | 207 / 268 ms | 36 | 88 / 142 ms |
| 1,024 / 2,048 | 144 | 363 / 425 ms | 72 | 187 / 240 ms |
| 4,096 / 512 | 576 | 1,397 / 1,462 ms | 288 | 712 / 769 ms |
| 16,384 / 128 | 2,304 | 5,557 / 5,624 ms | 1,152 | 2,520 / 2,588 ms |

For the isolated 16K request, the measured transfer duration accounts for about 99% and 97% of the respective median gaps. The remaining time includes client work, queueing and the next model step. Concurrent transfer durations overlap and their sum does not measure elapsed time. The test does not establish the performance of a different network or transfer protocol.

## Useful output under mixed load

Each repeat offered 16 requests over a ramp and recovery, including four of each shape above. For the primary ramp the caches start empty. The output tokens from requests meeting **both** first-token and completion deadlines count toward the rate, through final drain. Timing includes release delay. Every offer remains in the denominator.

| Configuration | First on time | Both on time | Useful tokens/s by repeat | Median | Seconds to drain¹ | Compute per 1,000 successes² |
|---|---:|---:|---|---:|---:|---:|
| Round robin | 48/48 | 48/48 | 126.7 / 126.4 / 125.9 | 126.4 | 93.1 | $3.16 |
| Tuned replicas | 48/48 | 48/48 | 122.1 / 119.5 / 115.6 | 119.5 | 98.5 | $3.34 |
| Split BF16 | 48/48 | 40/48 | 87.7 / 77.4 / 80.8 | 80.8 | 126.7 | $5.29 |
| Split FP8 | 48/48 | 48/48 | 115.9 / 110.9 / 122.2 | 115.9 | 101.6 | $3.45 |

¹ Median time from the start of the ramp through the last completion.

² Median repeat cost using the [historical Oregon rate](../../docs/live.md) of $0.9776 per instance-hour for both hosts during that interval. Excludes setup, priming, disk, addresses, storage and network.

All eight BF16 misses were **agent completions**. Only 4/12 agents met the 45 s limit. Chat, document and long-output requests each met both limits 12/12 in all four configurations. Agent completion ranged from 21.4 to 59.4 s with BF16 and 21.1 to 36.6 s with FP8. Peak sampled waiting requests on the decoder were 15 and 10 respectively. The worst observed dispatch lag across the primary ramps was 2.1 ms. No measured group recorded an engine preemption.

Seeding the first 75% of each shape on prefill-capable engines changed median useful output to 128.5, 126.2, 103.3 and 121.1 tokens/s in table order. BF16 improved to 44/48, with 8/12 agents on time. Every other arm again met 48/48. Seed work was outside the timed groups. The decoder's own prefix hits varied across repeats, so the FP8 speedup includes changes in reuse as well as smaller transfers.

## Scoring, correctness and limits

Both replica configurations tied on mixed successes. Round robin won the preregistered tiebreak on useful tokens/s. The table scores each split against that control.

| Required outcome | Split BF16 | Split FP8 |
|---|---:|---:|
| Reduce existing-stream p95 gap by ≥50% | 92.1% | 92.4% |
| Increase arrival p95 first-token time by ≤20% | 7.6% faster | 10.1% faster |
| Retain ≥90% of median useful tokens/s | **63.9%** | **91.7%** |
| Lose ≤1 percentage point of label accuracy | 0 pp | 0 pp |
| Unexplained handoff failures | 0 | 0 |
| Overall | Miss | Pass |

Each configuration retrieved **108/108** balanced single-letter labels. For these checks the decoder received the original prompt and predicted token one independently using transferred state. Its answer agreed with the producer 108/108 times for each split. The four-token label sequences also matched. Across the other 180 offers per configuration, 29 tuned, 46 BF16 and 76 FP8 output sequences differed from round robin. These changes are numerical diagnostics. The synthetic generations have no reference answer, and the label result cannot establish long-form quality.

All **576** measured split requests had matching NIXL transfer counts. For BF16 the decoder credited 869,760 tokens to remote state and 138,240 to local prefix hits. FP8 credited 737,664 and 270,336 respectively. Each computed exactly 180 additional prompt tokens locally, one per ordinary continuation. vLLM warned that the producer stopped one token short of the appended input and that transferred blocks might not be cached. The prompt-source counters reconcile with the appended token. The trial required failed KV loads to fail the request.

The initial attempt stopped after its first 36 retrievals. The generic prefill histogram included remotely supplied tokens and triggered a false fallback alarm. A replay of that trace showed 38,016 external tokens and zero local prompt computations. The scored attempt restarted all configurations on the same hosts with the per-source counter check. Both attempts used the same [frozen contract](../../plans/phase14-disaggregation.md). All four worker manifests and both source snapshots were verified. The first attempt contributes no scored offers.

Terraform released all nine temporary resources. AWS confirmed both instances terminated, both volumes deleted and both cutoffs and the temporary security group absent 106 minutes after launch. At the historical rate, charging both hosts through that check gives **$3.45** for compute. This estimate excludes storage, addresses and network charges. The private archives and reusable lab infrastructure remain. [Verification record](provenance.json)

## Implication for INV517

The re:Invent session *Inside the engine that powers Bedrock inference at scale* describes separating stages when prefill and decode latency goals conflict, with a bandwidth-sensitive handoff. This test reproduced both effects. It used one model, one producer-to-decoder ratio, TCP, three repeats and constructed traffic. It cannot forecast a larger fleet or validate the distinct [four-worker simulation](../2026-12-11-simulated-fleet/report.md).

For this pair, use full replicas for interactive serving. When the common prefix is already known, priming the replicas kept the existing gap near 57 ms with no multi-second handoff. A next test should add a caller-defined limit on time to token two, and compare decoder-side prefix residency against retransferring the common blocks. Keep the original first-token and mixed-load criteria for continuity.
