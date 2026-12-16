# Phase 11 · Unified inference gateway

## Problem and boundaries

Route the existing streaming chat and native decision POSTs plus state registration, handle decisions and deletion through one FastAPI gateway. Keep generation, token scheduling, decision batching, state storage and eviction in their respective backends. Preserve request bytes, response status and content type, SSE framing, upstream error bodies and retry guidance. A stopped native backend remains an expected 502 during model changes. This is a loopback research gateway.

## State, identity and authorization

Use a single configured state process, with a private registry partition per trusted owner. Optional server configuration maps bearer credentials to owners. The unconfigured lab has one trust scope. Generate the partition at gateway startup and overwrite incoming internal headers. The state backend keys both registration deduplication and handle access by partition. Keep the direct loopback scope distinct. Failed authorization returns 401. Foreign, deleted, expired and pre-restart handles return 404. Restarting either process requires registration again. A user-provided scope or handle alone grants no authority across owners. Keep all backends private and disable shared native prefix reuse in the live gateway trial.

## Admission, failure and concurrency

Limit body bytes and independently cap active and waiting requests per operation, including separate urgent and regular state decisions. Limit the number of concurrent body readers. Keep a slot through the final response byte or upstream close. A full gateway returns 429 with retry guidance. A backend capacity refusal preserves 503. Return 413 on oversize, 504 on queue or total timeout before headers, and 502 on upstream connection failure. Apply the total budget from request handling through streaming, with a separate gateway queue cutoff. Preserve the backend queue and caller-timeout fields. A midstream expiry ends the stream without synthesizing completion. Stop waiting on disconnect and close the upstream connection. Running GPU operations can still drain. Never retry a POST. Registration duplicates coalesce only within the same scope.

## Observability and acceptance

Associate model route, operation, request ID, priority, budget and trusted partition with each request. Limit metrics to fixed class and outcome labels, counters, current occupancy and timing. Exclude raw bodies, handles and credentials. Run real TCP tests for combined forwarding, ownership, overload, restart, expiration, timeout, cancellation and cleanup. Verify existing compatibility and CPU checks before provisioning.

Measure matched direct and gateway latency, first token, rejection, label agreement, probability shift, quality-adjusted goodput and attainment using the pinned engines sequentially on one authorized Oregon g6.2xlarge. Include cold registration and warm reuse, serial and burst controls. Score all offered decisions. Estimate 20–60 minutes at $0.9776/hour, plus roughly $0.01–0.04 for disk and IPv4 and small retained archives. Check the four-hour cutoff, restore archived snapshots and verify teardown and CI. Report limits of constructed inputs, one-process routing and sequential GPU residency.
