# Cross-request Decider state on one L4

At 16K state tokens, registering the state on the GPU took **4.73 s**. Once registered, **16 independently submitted questions finished in 1.27 s**, compared with 5.625 s for a fresh native joint request and 77.34 s for 16 independent full passes. The warm burst was 4.4× faster than the native joint request. The Phase 7 isolated profiler measured 5.60 s and 77.13 s for the corresponding native joint and full paths. Phase 8 used loopback HTTP and repeated every primary comparison three times. [Phase 7 replay](phase7-replay.csv) · [Earlier report](../2026-12-10-l4-decisions/report.md)

## Cost of the first and subsequent requests

Each time below is a median in seconds for 16 eight-candidate decisions. Registration is a separate, one-time operation. The GPU serial column sends a new request after the preceding answer arrives. The batched columns release 16 independent clients together. All serving and client threads share the same host.

| Raw state | GPU registration | Full passes | Native joint | GPU serial | GPU batched | CPU batched |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1K | 0.122 | 2.417 | 0.428 | 0.834 | 0.323 | 0.339 |
| 4K | 0.647 | 10.955 | 1.183 | 0.838 | 0.547 | 0.574 |
| 8K | 1.772 | 29.265 | 2.427 | 0.907 | 0.845 | 0.867 |
| 16K | 4.731 | 77.336 | 5.625 | 1.183 | 1.274 | 1.438 |

At 16K, a single fresh full query took 4.837 s. A registered GPU query took 0.075 s after registration. A single joint call on an already registered GPU state answered all 16 questions in 0.888 s. Adding the separately measured GPU registration and hot burst medians gives 6.00 s for a first burst. Subsequent bursts can reuse the registration. [Client observations](primary.csv) · [Registration measurements](registrations.csv)

![Latency for sixteen decisions and time to encode or transfer the frozen state](state-reuse.png)

The 16K raw state rendered to 16,397 tokens and occupied 288.2 MiB of frozen K/V, or 18 KiB per rendered token. Offloading it at registration took 42.5 ms. Restoring it once for a joint call took 25.6 ms. Sixteen serial CPU-tier lookups moved 4.50 GiB to the GPU. The batched burst moved 576.5 MiB at the median. At 16K the GPU-resident serial calls took 1.18 s, compared with 1.27 s for the simultaneous burst. Both paths avoided re-encoding the state. These are local host/device copies. Network transport and separate GPU workers would add costs outside this experiment. [Stage timings and transfer bytes](primary.csv)

## Answer agreement

Phase 8 reproduced **696/696** published-precision Phase 7 probability vectors across the two fresh reference paths and three repeats. The table compares each path to the fresh independent full passes. Each row covers 116 question inputs observed three times. An exact vector requires every reported candidate probability to match. A question passes the 0.02 tolerance only when every candidate is within that bound.

| Execution | Same top choice | Exact vector | Within 0.02 | Largest absolute change |
| --- | ---: | ---: | ---: | ---: |
| Native joint | 342/348 | 12/348 | 348/348 | 0.0146 |
| GPU, serial questions | 345/348 | 3/348 | 348/348 | 0.0163 |
| GPU, one joint call | 342/348 | 0/348 | 348/348 | 0.0146 |
| GPU, separate calls batched | 345/348 | 0/348 | 348/348 | 0.0187 |
| CPU, separate calls batched | 345/348 | 0/348 | 348/348 | 0.0187 |

At identical serial or joint execution shapes, CPU storage reproduced **696/696** GPU probability vectors exactly. Concurrent arrivals can change dispatch membership and question padding. In the native joint case the top-choice changes occurred on tickets 9 and 14 in the 16K, 16-question shape. The separate GPU-batched requests changed only ticket 14, on all three repeats. The choice-change table gives the full and cached winners, the gold route and their probability margins. These synthetic cases repeat across runs. The agreement rates measure numerical replay. The primary table also records correct answers against the routing labels. [Equivalence](equivalence.csv) · [Individual choice changes](choice-changes.csv)

## Batching different states

Each wave submitted eight separate requests against GPU-resident states. The first three performance columns are median decisions per second over three waves. The last columns give the median number of dispatches for the mixed policy and the median maximum distinct states in one dispatch. Alternating-length waves use the displayed base length and twice that length.

| State layout | Base length | Single | Same-handle batching | Mixed batching | Dispatches | Distinct states together |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| One shared state | 1K | 19.2 | 55.1 | 57.1 | 1 | 1 |
| One shared state | 4K | 18.9 | 41.0 | 41.1 | 1 | 1 |
| Eight distinct states | 1K | 19.2 | 19.1 | 58.4 | 1 | 8 |
| Eight distinct states | 4K | 18.9 | 18.9 | 40.8 | 1 | 8 |
| Eight states, two lengths | 1K | 19.2 | 19.1 | 35.7 | 4 | 3 |
| Eight states, two lengths | 4K | 18.5 | 18.4 | 23.6 | 5 | 3 |

At a 4K base length, batching eight distinct states delivered 40.8 decisions/s, compared with 18.9 decisions/s for separate dispatches. The mixed adapter concatenated per-row tensors only for equal rendered lengths. FIFO also required compatible requests to be contiguous, so arrival order affected the realized groups. Against per-lane full passes the mixed policy preserved 144/144 top choices. The mixed table also includes agreement with the unbatched registered-state path. [Mixed-state trials](mixed.csv)

## Queue policy and cache lifetime

A real 8K encoding held the non-preemptive worker while ten jobs arrived in a fixed order. One warm question had priority 0 and a 15 s dispatch deadline. Another expired after 50 ms in queue. All other jobs used priority 1. The following are median client latencies in seconds over four rounds per policy.

| Queued work | FIFO | Cache-aware |
| --- | ---: | ---: |
| Urgent warm question | 3.186 | 1.790 |
| Other warm questions | 3.235 | 1.932 |
| Cold registrations | 3.142 | 3.309 |
| Expired question, time to 504 | 1.731 | 1.721 |

The urgent question was dispatch 5 of nine successful queued jobs under FIFO and 1 under cache-aware scheduling in the first round. All 24 cold registrations across both policies completed. The slowest cold registration took 3.88 s under FIFO and 3.95 s under cache-aware scheduling. Cache-aware scheduling allows four bypasses before serving the oldest waiting job. Expired requests received 504 when dispatch resumed after the running encode. Four short finite backlogs measure this trade-off under the offered workload. [Per-job latency and service order](scheduling.csv)

Eight concurrent duplicate registrations produced one encode and one handle. Queries issued after deletion returned 404 while an already leased query completed with 200. Pinned capacity returned 503, and TTL expiry and LRU eviction both returned 404 on subsequent use. The follow-up used native whitespace rendering, checked exact padded-text replay, and released the worker's last local tensor reference. CUDA allocated memory was 9166.1 MiB before its lifecycle trials and 9166.1 MiB after expiry. The registry ended with zero entries, bytes and leases. [Lifecycle outcomes](lifecycle.json)

## Bidirectional state mutations

The meeting control evaluated two questions against the old handle, a freshly registered state and a full recomputation. The tensor probe independently measured common-prefix changes in every K/V-writing layer. The API and tensor probe use different prepended instructions, with the same original meeting state.

| Mutation | Common tokens | Changed / inspected K/V elements | Fresh tool / intent | Fresh vs full choices | Old vs full choices |
| --- | ---: | ---: | --- | ---: | ---: |
| unchanged | 22 | 0/202,752 | calendar/create | 2/2 | 2/2 |
| append | 17 | 144,474/156,672 | mail/create | 2/2 | 1/2 |
| edit | 9 | 74,701/82,944 | calendar/cancel | 2/2 | 1/2 |
| prepend | 8 | 68,085/73,728 | calendar/create | 2/2 | 2/2 |

Appending a correction changed 92.2% of the inspected elements in the unchanged token prefix. The original handle still chose the calendar tool after the appended correction. The new handle and the full pass both chose mail. The prepended instruction retained the original top choices while changing their probabilities. The adapter re-encodes each edited, appended or prepended state and uses a fresh handle. [Mutation controls](mutations.csv)

## Reproducibility

One Oregon g6.2xlarge with an NVIDIA L4 ran the pinned Phase 7 model and serving dependencies. The primary archive and follow-up lifecycle archive were restored from private storage and checked against their full manifests. The Phase 7 baseline archive was independently checked against its published digest. Both Phase 8 source archives were restored and verified. A local wrapper edit during collection caused a trailing shell parse error after the primary GPU invocation completed. The resume command confirmed remote success and the complete raw manifest. AWS reported the instance terminated, the root volume deleted and the independent cutoff removed 37 min 29 s after launch. The lab retains the private raw archives, source snapshots and analysis bundle with two MLflow runs. [Provenance](provenance.json) · [API, configuration and reproduction commands](../../docs/phase8-state-reuse.md)
