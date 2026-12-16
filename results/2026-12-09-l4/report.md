# Qwen and Strands Decider on one L4

On December 9, 2026, one Oregon EC2 g6.2xlarge completed all **832 measured generation requests** across 26 load groups. With 112 input tokens, increasing concurrency from 1 to 16 raised aggregate output from 29.6 to 355.2 tokens/s. With 1,616 input tokens, the same change raised aggregate output from 24.0 to 92.8 tokens/s and increased p95 time to first token from 264 ms to 3.95 seconds.

## Generative baseline

Each fixed-concurrency row reports the median of three repeats. Each repeat used one warm-up followed by 32 streaming requests, with 32 generated tokens per request. TTFT is client time to first token. Inter-token time comes from the native engine histogram. Per-stream decode speed covers the interval from the first to last token.

| Input tokens | Concurrent requests | Aggregate output (tok/s) | Median per-stream decode (tok/s) | p95 TTFT (ms) | Mean inter-token time (ms) | p95 end-to-end (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 112 | 1 | 29.6 | 30.1 | 52 | 33.2 | 1,082 |
| 112 | 4 | 108.5 | 28.9 | 109 | 34.8 | 1,183 |
| 112 | 8 | 201.9 | 28.4 | 181 | 35.5 | 1,275 |
| 112 | 16 | 355.2 | 27.5 | 320 | 37.1 | 1,446 |
| 1,616 | 1 | 24.0 | 28.9 | 264 | 34.6 | 1,338 |
| 1,616 | 4 | 58.3 | 20.9 | 834 | 50.5 | 2,201 |
| 1,616 | 8 | 78.2 | 12.8 | 1,662 | 76.1 | 3,833 |
| 1,616 | 16 | 92.8 | 7.4 | 3,953 | 120.2 | 8,138 |

For the longer prompts, mean engine queue time increased from 0.01 to 714 ms, and mean prefill time rose from 254 to 792 ms. Sampled GPU utilization was above 99% at both ends of this sweep. Utilization alone gave little indication of the latency users saw. The [per-repeat CSV](summary.csv) includes input throughput, tokenizer timing, queue and prefill metrics, client token gaps and peak GPU memory.

![Aggregate output, first-token latency, inter-token time and per-stream decode speed by prompt length and concurrency](throughput-latency.png)

Point labels give concurrency. The 96-word and 1,600-word synthetic inputs produced exactly 112 and 1,616 prompt tokens after chat templating.

The seeded open-loop trial used exponentially distributed interarrival times at a configured six requests/s. The burst trial sent groups of eight at the same nominal rate. Each completed 32 requests. Open-loop p95 TTFT was 122 ms with 123.4 output tokens/s. Burst p95 TTFT was 185 ms with 193.8 output tokens/s. These are single short traces. Sustained overload and recovery are separate experiments.

## Gateway and typed decisions

Each row uses eight matched pairs after warming both routes. The harness alternated which route went first. Added latency is the median of the within-pair differences.

| Request | Direct median (ms) | Gateway median (ms) | Added latency (ms) |
|---|---:|---:|---:|
| Qwen generation, first token | 51.63 | 53.07 | +1.39 |
| Qwen generation, end to end | 1,080.86 | 1,082.36 | +1.39 |
| Decider, one question | 55.04 | 57.01 | +1.93 |
| Decider, two questions sharing state | 102.59 | 103.99 | +1.90 |

Qwen returned identical text for all eight pairs, and its first content arrived before the stream finished. Decider returned identical choices, probabilities and confidence values through both routes. For the meeting request, it selected the calendar tool with probability 0.9999 and the create action with probability 0.9994. Its native health endpoint reported the Transformers backend, CUDA BF16 and within-request state reuse. This one state establishes API compatibility. Accuracy, calibration and reuse across separate requests require separate evaluations. [Paired results](gateway-overhead.json)

## Reproduce or inspect

The host ran vLLM 0.35.0 with PyTorch 2.14.0+cu132 on NVIDIA driver 620.70.10. The baseline used BF16, eager execution, a 4,096-token model limit and disabled prefix caching. A Qwen3-0.6B stream verified the GPU path before the 4B sweep. Strands Decider 0.4.0 used its native E2B v2 checkpoint in a separate container. The engines occupied the GPU sequentially. [Model revisions and image digest](../../serving/models.env) · [Workload configuration](../../experiments/baseline.json)

The archive for run `20261209T191804Z-3ef1727f` contains the 29 completed MLflow runs, request-level traces, warm-ups, Prometheus snapshots, one-second GPU samples, engine logs and a SHA-256 manifest covering 153 files. The source archive digest is `3d9177864ace46dc13e5e54e799768ff32b6d623a360fde920bf236ed4ba22fe`. Results and weights used encrypted EBS. The instance also exposed 419 GiB of disposable NVMe.

From this checkout, restore the archive using the authenticated operator profile. AWS CLI sync also restores the checksum manifest.

```bash
bucket=$(scripts/lab bucket)
run=20261209T191804Z-3ef1727f
aws s3 sync "s3://$bucket/runs/$run/" ".lab/$run/out/"
(cd ".lab/$run/out" && shasum -a 256 -c SHA256SUMS)
uv run --extra trial python benchmarks/report.py ".lab/$run/out"
```

## Persistence and deployment checks

Planning the running deployment a second time produced zero Terraform changes. After stopping EC2, a fresh S3 download passed all 153 checksums and contained all 29 finished MLflow records. The encrypted 220 GiB root volume stayed attached. AWS initially returned `InsufficientInstanceCapacity` when restarting the stopped G6 in its original zone. The first subsequent retry started the same instance. SSM then verified the entire checksum manifest against the files on EBS.

EC2 confirmed termination of the trial instance and deletion of its EBS volume. The full interval from first launch to verified termination was 54.6 minutes, including the stopped interval. At $0.9776 per instance-hour, this bounds compute at $0.89. Storage, public IPv4, requests and CI are priced separately. The private S3 archive remains available after teardown.
