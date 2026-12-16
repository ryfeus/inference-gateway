# Reusing Decider state across HTTP requests

Phase 8 extends the frozen state used inside a native multi-question Decider call to the lifetime of an explicit handle. It uses Phase 7's pinned E2B model, tokenizer, Transformers backend, CUDA BF16 weights and CPU decision head. The new service runs in one loopback-only container with one GPU worker and one trust scope. Handles disappear on process exit. [Phase 7 procedure](phase7-decisions.md) · [Feature contract](../plans/phase8-state-contract.md)

## Register, evaluate and release

1. Send `POST /states` with `{"state":"Please schedule a meeting.","tier":"gpu"}`. The response contains `state_id`, `state_tokens`, frozen tensor `bytes`, `tier`, registration `status` and timing for the original encode. Accepted tiers are `gpu` and `cpu`. A duplicate returns the existing handle. Concurrent duplicates wait for the first encoding.
2. Send `POST /states/{state_id}/decisions` with the native named questions. The example below returns a named choice, candidate probabilities and dispatch timing. Multiple independent callers can use the same handle.
3. Send `DELETE /states/{state_id}` to retire the handle. Subsequent calls return 404. Work already holding a lease can finish. A new registration receives a fresh handle.

```json
{
  "questions": {
    "tool": {
      "type": "choice",
      "instructions": "Which tool should handle the request?",
      "criteria": {"calendar": "Appointments and meetings", "mail": "Sending email"}
    }
  },
  "batching": "same",
  "priority": 1,
  "deadline_ms": 5000
}
```

The digest uses the exact input text and storage tier within a namespace derived from the checkpoint revision, tokenizer and readout digests, runtime versions, adapter, dtype, attention configuration and trust scope. Question rendering retains native option order and the 32,768-token validated context limit. Registration strips surrounding whitespace for native tokenization while retaining it in the cache key. The adapter calls version-specific native methods to freeze each writing layer's keys and values. Text mutations register a fresh state. [Frozen-state adapter](../serving/state/backend.py)

The shared cache budget is 1,536 MiB across CPU and GPU, with 16 entries and a 900-second idle TTL. Reservations, in-flight loads and retired entries with active users consume capacity. Idle entries are evicted least recently used. A state larger than the budget returns 413. Fully pinned capacity or a full 256-job queue returns 503. Device scratch space, the model and temporary CPU-to-GPU restores are additional allocations. The CPU tier copies one state per distinct handle per dispatch and frees the temporary device copy after evaluation. [Registry](../serving/state/registry.py)

## Scheduling and numerical controls

Encoding, native reference execution and question evaluation share one non-preemptive worker. With `batching: single`, each request gets a separate dispatch. With `same`, a four-millisecond collection window allows up to 16 requests sharing one handle to run together. With `mixed`, the adapter can stack frozen K/V by row when distinct states have equal rendered lengths. Batch limits from the native backend still apply to individual GPU passes. Unequal lengths require separate absolute position offsets and separate dispatches. [Scheduler](../serving/state/scheduler.py)

For the original same and mixed modes, FIFO groups contiguous compatible jobs. Cache-aware scheduling first compares priority (0 highest), then favors questions on ready states, followed by the earliest queue deadline and oldest arrival. After four dispatches that bypass the oldest waiting job, that job goes first. An expired queue deadline produces 504, including while another job is running. A running GPU operation completes before another job starts. The four-bypass bound is in dispatches. Its elapsed time depends on the work in each dispatch.

Each primary cell replays one fingerprinted Phase 7 state and its exact eight-candidate questions. The matrix has four state lengths (1K–16K) and four question counts (1, 4, 8, 16). Three repeats vary cell and execution order. Reference arms use independent one-question full passes or one native joint request. GPU and CPU tiers each run serial calls, one joint call and parallel one-question calls. Hot measurements start after registration. Per-group wall time includes client submission through reading all responses. The tables also give cold registration and synchronized stage times. Shared dispatches count once for transfer bytes and stage timings. Blank native stage fields indicate that the reference path supplied only end-to-end timing.

The mixed-state and policy workloads use GPU-resident entries. The mixed-state workload submits eight one-question calls against one state, eight distinct equal-length states, or alternating state lengths. A separate policy workload queues ten jobs behind a real 8K-token encoding, including cold registrations, ready questions and two deadlines. The short mutation control examines common-prefix K/V directly and compares full, fresh-handle and old-handle decisions. All inputs are synthetic. The reducer validates complete probability vectors and compares each mode against both fresh baselines. Published vectors are rounded by the native readout. A per-question maximum absolute change of 0.02 is the predefined diagnostic threshold. [Driver](../benchmarks/state_trial.py) · [Tensor probe](../serving/state/mutation_probe.py)

## Reproduce the measurements

With an approved Oregon window and a refreshed AWS profile, run the following from the repository root. The provisioner installs an independent four-hour cutoff. The retained private storage includes the source snapshot, raw per-request results, device samples, logs and final checksums.

```bash
export AWS_REGION=us-west-2 TF_VAR_availability_zone=""
scripts/lab plan
scripts/lab provision
make live-phase8
scripts/lab teardown
```

For a single arm set `LAB_PHASE8_ARM` to `prepare`, `primary`, `policies`, `mutation` or `lifecycle`. A disconnected client can collect the existing invocation with `python3 scripts/run_live.py --resume .lab/<run>`. Restore the corresponding Phase 7 primary archive for exact replay validation.

```bash
python3 benchmarks/state_report.py .lab/<phase8>/out .lab/<phase7>/out .lab/phase8-tables
uv run --frozen --extra trial python benchmarks/state_figures.py .lab/phase8-tables --tracking .lab/phase8-tracking
```

For the recorded experiment, add `--lifecycle .lab/<control>/out` to the reducer to include the follow-up whitespace and memory-release controls. The follow-up uses the native whitespace renderer and removes a worker-local reference to the most recently encoded tensor. The primary timing workload uses already-trimmed states. MLflow records one run per storage tier, including the settings, tail-shape timing, answer agreement and evidence tables. Ordinary `make check` and `make verify` run without cloud credentials.

The verified analysis bundle is stored under the existing private bucket’s `runs/analysis-phase8/` prefix, named by its SHA-256 digest, `65e9429ef25e938571d8fa60aa9d99d8a8683a33664deb3e0d0e316c258da9d4`. It includes the report, CSV tables, figure, both MLflow runs and their artifacts. The recorded source and raw manifest digests are in the [published provenance](../results/2026-12-10-l4-state-reuse/provenance.json).

## Phase 8.6 scheduling extensions

The loopback API retains the original `deadline_ms` field for the latest permitted dispatch after admission. The optional `caller_timeout_ms` starts before question rendering. It limits how long the decision caller waits. Both expiry paths return 504. The HTTP bridge checks disconnects while waiting. Queued work releases its lease when cancelled. An active operation finishes on the single device and its abandoned result is discarded. A queued shared registration loses its reservation when the last waiting caller leaves. Active registration can finish and populate the cache.

The scheduler keeps FIFO as the default. `--policy cache-aware` favors higher priority and ready states. `--policy deadline` chooses the earliest dispatch or caller cutoff. After four bypasses the oldest pending request leads a dispatch. `--max-queue` bounds waiting jobs. `--work-ms` optionally bounds the sum of their estimated service times. `--reserve` protects priority-zero slots and the same fraction of the work budget. Limits apply to queued work and 503 signals a capacity refusal. The worker cannot preempt a running encode.

Use `--window-ms` to set collection delay. `--adaptive` ends collection early when four jobs are waiting or estimated service would consume the remaining deadline. The new `bucket` batching mode may skip intervening lengths. Each batch still requires equal absolute position offsets and equal priority. `--copy-mib` caps a conservative temporary KV estimate for CPU restoration and mixed-state row copies. The default is 512 MiB. Activations, native scratch and allocator reservation are measured separately from KV. The original `--max-mib` applies across tiers unless `--cpu-mib` sets an independent CPU limit. In that configuration the tiers still share a slot limit. Health reports resident and pending reservation bytes per tier, lease counts, refusals and discarded work.

The live ramp calibrates service anchors on the running backend. CLI defaults use the nominal coefficients in [Costs](../serving/state/scheduler.py). The report records calibration, measured service and offered outcomes for evaluating these estimates.
