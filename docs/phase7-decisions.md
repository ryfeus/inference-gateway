# Measuring typed decisions on one L4

Phase 7 compares Strands Decider E2B v2 with Qwen3-4B-Instruct-2507 serving the same labeled decisions. Run both engines sequentially on the managed GPU. The driver times loopback HTTP, including the server queue. The isolated stage profiler runs before the Decider HTTP server starts. [Model revisions](../serving/models.env) · [Decider dependency hashes](../serving/decision/requirements.lock)

## Reproduce the trial

With a verified AWS profile, an approved Oregon GPU window and the lab storage already configured, run the following from the repository root. The empty availability-zone setting lets EC2 choose among the regional default subnets.

```bash
export AWS_REGION=us-west-2 TF_VAR_availability_zone=""
scripts/lab plan
scripts/lab provision
make live-phase7
LAB_PHASE7_ARM=qwen-split make live-phase7
scripts/lab teardown
```

The live driver stages an allowlisted source archive, verifies its SHA-256 on the host, serializes GPU ownership, periodically copies observations to the private artifact bucket, then downloads and verifies the final manifest. The host has an independent termination schedule. A run can also select preparation, Decider or Qwen with `LAB_PHASE7_ARM`. To collect an existing invocation after a client disconnect, use `python3 scripts/run_live.py --resume .lab/<run>`.

After collection, pass the two arm output directories to the reducer. Use the same directory twice for a combined run. The reducer checks grid dimensions, record identities, candidate probabilities, matched input digests and all profile shapes. It retains failures in a separate table and charges their elapsed time to group throughput.

```bash
python3 benchmarks/decision_report.py .lab/<run>/out .lab/<run>/out .lab/phase7-tables
```

## Inputs and timing

The full Cartesian matrix crosses four raw Decider state-token lengths, four question counts, four candidate counts and four simultaneous-client counts. The 16 tickets in each state describe a domain and a requested operation. Neutral padding separates the first eight tickets from the last eight. Each engine sees identical text and candidate meanings for a given lane. Each candidate set includes the correct action and sampled alternatives from 64 routes. Decider receives an ordered question map. Qwen receives a chat-formatted completion prompt and a single-token alphabet verified with the pinned tokenizer. A decision's gold label and its index in the candidate list are independent. [Workload generator](../benchmarks/decision_cases.py) · [Dimensions and seed](../experiments/decisions.json)

Each matrix cell has one synchronized wave. An additional 1K-state, four-question, eight-candidate workload repeats three times at each client count. The Phase 1 meeting controls repeat eight times each after warm-up. For probability calibration, a separate set has twelve short single-question cases in each of five families, with three phrasings for each of four correct labels. The cases are synthetic and were written before measuring either model.

Request latency starts at HTTP dispatch and ends after reading the complete response body. Shared wave duration runs from synchronized release through client response validation. Decisions/s counts successfully validated answers divided by total wave duration. The client prepares payloads and sizes the state before release. Server-side tokenization is included in latency. Grid p95 values interpolate between observed latencies within each wave. At one client the cell contains one observation. A server's input-token usage also includes question framing and candidates and depends on its tokenizer.

Decider's server admits one backend request at a time with a 300-second queue timeout. Qwen uses eager BF16, 16 sequence slots, 2,048-token chunked prefill, a 32,768-token context and disabled prefix caching. Qwen emits one greedy code per question in a single completion. Later answers can attend to earlier answers and other questions. The driver requests the log probabilities of every admissible token and renormalizes over that question's candidates. Each native probability vector follows the question's candidate order. Calibration uses chosen-label probability, ten equal-width confidence bins and multiclass Brier score (sum of squared errors over candidates).

## Native stage boundaries

The released server selects the decision engine using the checkpoint interface. The CPU renderer tokenizes one state and each question's instructions and criteria. A single question uses one fused backbone pass. With multiple questions, the default Transformers backend encodes the shared state once, freezes its per-layer keys and values, then evaluates one or more batches of padded questions. Each state token attends to the entire state. Each question sees the state and all its own tokens. Other questions and padding are excluded. The attention implementation overrides Gemma's causal and sliding-window masks. The batch cap is 32 question rows and a budget of 65,536 row-tokens, with at least one row per batch. The cache lifetime is one backend call. [Pinned implementation package](https://pypi.org/project/strands-decider/0.4.0/) · [Pinned checkpoint configuration](https://huggingface.co/StrandsAgents/strands-decider-E2B-gemma4-v2-2611/blob/eca68159a790d1e7ff93559d166dc3fbe24d5975/decision_config.json)

The backend copies the final normalized hidden row at each question's last valid token to the CPU. The 255-row trained readout projects those rows, emulating BF16 rounding, applies a tanh soft cap of 30 and temperature of 1.5456, and normalizes across the legal codes. The server rounds reported probabilities to four decimal places. The profiler times CPU rendering, synchronized backbone passes and CPU readout separately. It counts distinct GPU storage behind state-cache tensors, CPU row bytes and peak PyTorch allocations. One-second device samples include CUDA context, allocator reservations and engine pools. The report distinguishes these measures. [Stage profiler](../benchmarks/decision_profile.py)

To generate the figures and a local MLflow experiment after reduction, run the following with the trial dependencies installed. MLflow stores one run per engine with model revisions, workload dimensions, aggregate measures and the exported evidence tables.

```bash
uv run --frozen --extra trial python benchmarks/decision_figures.py .lab/phase7-tables --tracking .lab/phase7-tracking
```

In the released Python wheel, the dispatch path is `server.py` → `decision.DecisionEngine.evaluate` → `backends.transformers.TransformersBackend.forward` → `core.readout.read`. The mask and frozen cache live in `backends/transformers_attention.py`. The checkpoint's reported input-token count charges the shared state once and adds the rendered length of each question.

## Matched Qwen output-format control

After observing the primary results, we added a paired diagnostic on the same worker. It replays four original states for each of four shapes (1K or 16K state tokens, four or sixteen questions, eight candidates). For each state it runs one joint completion and then the same questions as independent, serial, single-code completions, or the opposite order on alternating lanes. Both modes use one client and disabled prefix caching. Each independent call receives the original state, instruction, ordered candidates and gold label. The joint response is also matched to its original four-client case by payload digest. Run this control while the approved worker is active, before teardown.

```bash
python3 benchmarks/decision_representation_report.py .lab/<primary>/out .lab/<diagnostic>/out .lab/phase7-tables
```

Splitting changes both the set of visible questions and the number of times Qwen processes the state. The diagnostic measures their combined effect on choices and elapsed time. Its states are a selected subset of the primary workload.

The retained analysis archive is under the private lab bucket's `runs/analysis-phase7/` prefix, named for its SHA-256 digest. The December 10 analysis digest is `01cc969b7b057c8408f9d42260dd7f77dc56b0da7bedc961beaa2ab3e27b8ed4`. It contains the report, portable evidence tables and figures, and the local MLflow database and artifacts. Each primary or diagnostic invocation retains its own source hash and manifest. [Published provenance](../results/2026-12-10-l4-decisions/provenance.json)
