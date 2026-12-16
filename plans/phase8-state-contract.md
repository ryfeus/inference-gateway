# Registered Decider state on one L4

Reuse the pinned Phase 7 text backbone, tokenizer, checkpoint and CPU decision head. The native Transformers backend writes keys and values to a StateCache during the bidirectional state pass. After freeze, question evaluation reads these tensors and concatenates fresh question keys and values. This permits an experimental process-local adapter over the pinned implementation.

## API and lifetime

POST /states registers exact text in GPU or CPU memory and returns an opaque handle. POST /states/{id}/decisions accepts named questions in native format and returns native answers. DELETE /states/{id} immediately retires the handle. Already admitted work retains its lease through completion. Unknown or retired handles return 404. A fresh registration after removal obtains a new handle. The server binds to loopback in a dedicated container with one configured trust scope.

Index registrations by runtime compatibility, exact content and storage tier. The compatibility identity includes model revision, tokenizer digest, runtime and adapter version, dtype, attention configuration and trust scope. Coalesce concurrent misses and publish a handle only after successful encoding. Failed encoding releases the reservation and permits retry. Bound resident frozen-state bytes and entry count, evict idle least-recently-used entries under pressure, and expire idle entries by monotonic TTL. A failed admission must preserve active leases. Bound queued work and reclaim leases on errors, disconnects and expiry.

## Execution and validation

Use one GPU worker with logical encode and evaluation queues. Compare FIFO and a cache-aware scheduler with bounded preference for ready questions. Observe priorities, queue deadlines and non-preemptive execution. Group independent requests against the same state. Test a separate adapter path for distinct equal-length frozen states and keep unequal lengths in separate launches. Compare GPU residency with CPU offload and restore, including actual bytes and synchronized transfer costs.

Replay Phase 7 payloads at 1K, 4K, 8K and 16K with eight candidates. Compare independent full passes, native within-request sharing and separately submitted registered-state questions. Record complete probability vectors, top choices, absolute differences, timing and group shape. Require exact agreement for lossless storage replay at identical computation shape. Compare other shapes empirically to both references, retaining any differences including near ties. Report fractions within 0.02 absolute probability drift (a diagnostic threshold chosen against the Phase 7 maximum of 0.0146), independently of top-choice agreement.

Edit, append and prepend state text, then compare fresh handles to full recomputation. Inspect whether the common prefix of an appended bidirectional state has identical KV. Test duplicate suppression, rejected admissions, deletion during use, TTL, retries and deterministic dispatch with credential-free fixtures. Run the opt-in live comparison on the approved Oregon hardware, verify the raw archive, remove the worker and record the measurements and limitations.
