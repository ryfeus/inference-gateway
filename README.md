# Inference Gateway

**How many useful answers reach the caller before the deadline?** On one NVIDIA L4, a server finished all 108 requests in a bursty workload. Only 29 met both latency targets. A token budget admitted 52, delivered all 52 on time and turned away 56. [Reproduce the count in Lab 01](labs/01-goodput.md).

This is a research gateway and a course in measuring inference systems. The experiments cover streaming generation, typed decisions, cache reuse, placement across GPUs and fleet simulation. The [39 reports](results/README.md#experiment-directory) include the cases where a policy failed.

Reading *The model is the easy part*? [Find the evidence for each section](docs/article-evidence.md), check the two-L4 admission counts and locate the code behind the examples.

![Timely delivery and recovery under six admission policies](results/2026-12-10-l4-overload/attainment-and-recovery.png)

## Start on a laptop

Use a shell and Python 3.12. From the repository root, check the published evidence and run the first [exercise](labs/01-goodput.md). The ten lessons use Python's standard library and checked-in data. No models, credentials or GPU are needed.

```bash
python3 scripts/check_repository_rails.py
```

| Lab | Question | What you will compute |
|---|---|---|
| [01 · Goodput](labs/01-goodput.md) | What did callers actually receive? | On-time responses per offer |
| [02 · Memory](labs/02-memory.md) | When does a smaller cache entry help? | Delivery at a fixed memory budget |
| [03 · Scheduling](labs/03-scheduling.md) | Who benefits from reserving capacity? | Correct decisions across workloads |
| [04 · Context](labs/04-context.md) | Can a faster model miss more deadlines? | Throughput and quality on paired inputs |
| [05 · Contracts](labs/05-contracts.md) | What can get lost at the gateway? | The effect of removing a grammar |
| [06 · Simulation](labs/06-simulation.md) | When does a forecast stop working? | Prediction error at tied releases |
| [07 · Placement](labs/07-placement.md) | Can one cold request cause a cascade? | The effect of a cache miss versus a delay |
| [08 · Recovery](labs/08-recovery.md) | When should a replica take over? | Target and bystander outcomes |
| [09 · Batching](labs/09-batching.md) | Does batching change the conclusion? | Delivery with and without a guard |
| [10 · Economics](labs/10-economics.md) | What does a timely answer cost? | Compute through drain and scaling tradeoffs |

## Run the code

Install [uv](https://docs.astral.sh/uv/) for the benchmark suite. The first setup downloads Python dependencies. Tests use temporary files and loopback sockets. Full verification also builds the package and validates Terraform with the backend disabled. Install Terraform 1.10 or later for that step.

```bash
make setup
make check
make verify
```

- [Replay a CPU simulation](docs/phase12-simulation.md) or [rebuild the cost tables](docs/phase24-cost.md) with the supplied inputs. For plotting and local tracking use `uv sync --frozen --all-groups --extra trial`.
- Explore the [FastAPI gateway](src/inference_lab/main.py), [admission policy](src/inference_lab/admission.py), [state scheduler](serving/state/scheduler.py) and [gateway experiments](docs/phase11-gateway.md). The gateway uses a single upstream attempt. Fault injection belongs to the experimental client.
- [Run your own GPU trial](docs/live.md) only after reviewing the resource plan and costs. The original measurements used self-hosted L4 and L40S workers. The public infrastructure adaptations have been checked offline.

## Read the evidence

Each result directory contains a report and supporting tables. **Measured** refers to a recorded hardware or loopback run. **Simulated** uses a model of service and demand. **Derived** reuses existing measurements. Hardware, deadlines and the unit of observation vary by study. Compare matched workloads and keep refusals in the denominator.

![Routing and latency under continuous batching](results/2026-12-14-l4-batching/batching.png)

[Findings](results/README.md) · [Replay reference](docs/replay.md) · [Limitations](knowledge/known-limitations.json) · [MIT license](LICENSE)

The repository distributes code and research results. Model weights, original worker archives and third-party traces are external. See the [trace preparation guide](docs/phase17a-residency.md) for source attribution and local preparation.
