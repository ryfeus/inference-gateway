# Unified inference gateway

The gateway is a single-process research service on a trusted host. It routes each operation to one fixed backend and holds one admission slot while that operation is in flight. vLLM still schedules generation. The [decision scheduler](phase8-state-reuse.md) still owns batching, leases, cache eviction and GPU dispatch.

## Start locally

Run the gateway with the project environment and disable access logs because state URLs contain opaque handles.

```bash
uv run --frozen uvicorn inference_lab.main:app --host 127.0.0.1 --port 8080 --no-access-log
```

Run the desired backends separately. The [single-GPU trial](../scripts/phase11-trial.sh) starts each engine in turn. A route with no listening backend returns 502. For multiple routes on CPU, run `make check` to exercise the TCP fixtures.

| Method and route | Backend setting | Default loopback port | Admission class |
|---|---|---:|---|
| POST `/v1/chat/completions` | `GENERATIVE_URL` | 8001 | chat |
| POST `/v1/systemone` | `DECISION_URL` | 8002 | decision |
| POST `/states` | `STATE_URL` | 8000 | register |
| POST `/states/{handle}/decisions` | `STATE_URL` | 8000 | urgent for numeric priority 0, otherwise query |
| DELETE `/states/{handle}` | `STATE_URL` | 8000 | delete |
| GET `/metrics` | Gateway process | 8080 | local counters |

Configure backend URLs as trusted server origins. Each request gets a fresh ID, returned in `X-Gateway-Request-ID` and sent upstream in `X-Request-ID`. The gateway sets `X-Lab-Operation`, `X-Lab-Model`, `X-Lab-Priority` and `X-Lab-Remaining-Ms`. Set `GENERATION_MODEL` and `DECISION_MODEL` to the deployed revisions for the two routes. Otherwise they use the aliases `generation` and `decision`. The native request body, including the requested chat model and the state scheduler's own timing fields, is forwarded unchanged. This metadata describes routing and available time. It cannot force a backend to interrupt execution.

## Ownership and lifecycle

Keep this process, the counters and all upstream ports private. The default is one shared local owner. For separate state owners set `GATEWAY_OWNERS` privately to a nonempty JSON mapping from bearer credentials to owner names. With this enabled, send the credential as an HTTP Bearer authorization header on each inference or state operation. Invalid credentials return 401. Credentials mapped to the same owner share state. Caller-supplied scope headers, cookies and authorization headers never go upstream.

The gateway generates a random partition for each owner at startup. The private state process trusts only callers on its loopback socket to set the internal partition header. It keys duplicate suppression by partition and checks it on query and deletion. Direct calls have their own default partition. A process with direct access to the backend is inside the trust boundary. There is no distributed ownership directory, tenant quota, isolation of shared GPU capacity or general isolation of native engine caches. Keep prefix reuse disabled on shared engines. This setup does not provide production multi-tenant security.

Register again after either process restarts, an entry expires, or a handle is evicted or deleted. Those cases and a foreign handle all return 404. After a gateway restart, unreachable backend entries remain eligible for eviction or expiry. Outstanding work may retain leases until it finishes. A disconnect before the registration response reaches the client can leave an entry resident. Re-registering identical state in the same owner, tier and backend namespace can hit or coalesce.

## Budgets and backpressure

| Class | Active | Waiting | Queue cap in ms | Total cap in ms |
|---|---:|---:|---:|---:|
| chat | 4 | 4 | 5,000 | 120,000 |
| decision | 4 | 4 | 1,000 | 120,000 |
| register | 2 | 2 | 5,000 | 120,000 |
| query | 6 | 6 | 950 | 30,000 |
| urgent | 3 | 3 | 450 | 30,000 |
| delete | 2 | 2 | 1,000 | 5,000 |

Independent caps also bound the number of urgent requests that can reach the decision scheduler. In the [24-request waves](../results/2026-12-11-l4-unified-gateway/report.md#what-changed-under-overload), this configuration rejected half the urgent offers. Measure each class before selecting a limit.

Override any complete class with `GATEWAY_LIMITS`, for example `{"decision":{"active":2,"waiting":1,"queue_ms":100,"timeout_ms":2500}}`. A single process limits concurrent body readers to the sum of all active and waiting capacities. Bodies above 4 MiB return 413. A full reader pool or class returns 429. Upstream status and error bodies pass through, including 503 when backend capacity is pinned. For 429 and 503 the gateway preserves upstream `Retry-After` or supplies one second. It makes one attempt per admitted call.

- `X-Queue-Timeout-Ms` limits time waiting for a gateway slot after reading the body. Zero allows immediate dispatch only.
- `X-Timeout-Ms` limits total time from request handling through body read, queue, upstream response and streaming. Both headers can lower the server caps. Use finite nonnegative numbers. State calls use the regular read cap until the JSON priority is known.
- The state API's `deadline_ms` and `caller_timeout_ms` apply inside its own scheduler. The trial scores separate elapsed-time objectives without imposing those objectives as transport cutoffs.
- A deadline before headers yields 504. After headers the gateway can only end the response. Check for the final SSE `[DONE]` marker or a valid complete native response. On disconnect the gateway stops waiting, releases capacity and closes the upstream stream. A running GPU kernel may finish after this point.

The unauthenticated loopback metrics endpoint reports per-class active and waiting counts, completed attempts, cumulative queue and dispatch-lifecycle milliseconds and outcome counts. It omits request IDs, handles, owners, headers and payloads. Counters reset on process restart. The [plot script](../benchmarks/gateway_figures.py) consumes the portable tables and can log individual trials to a local MLflow database.
