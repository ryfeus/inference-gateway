# Phase 8.6 · Decision scheduling and overload

## Problem and boundaries

Measure how non-preemptive cold state encodes delay urgent cached questions on one L4. Use the existing loopback server, scheduler, Decider backend, process-local leases and equal-position batching. Run the timed matrix through the production scheduler inside the model container. The elapsed clock starts at the scheduled release, includes event-loop lag, tokenization, admission and drain, and excludes HTTP transport. Verify the HTTP bridge with CPU tests.

## Contract

Keep the existing queue deadline in milliseconds as a latest dispatch time. Add an optional caller timeout from decision submission, discard late results and observe disconnects. A queued withdrawal releases its lease promptly. An active operation owns its lease until the worker drains, even if its result is abandoned. Cancel an unstarted shared registration only when its final waiter leaves. Preserve duplicate encoding suppression, retry after failure and invalidation on deletion. Reject work before evicting useful states where possible. Handles never survive a restart or refer to replacement content. The worker stays local, with no authorization or persistence changes.

Keep bounded FIFO and cache-aware priority with a four-dispatch aging bound. Compare estimated queued work, protected urgent capacity and earliest deadline with the same aging bound. Account for candidate counts, question tokens, state size and CPU restore, then calibrate with actual single-device service times. Count GPU and CPU resident storage and outstanding reservations separately. Bound temporary KV copies and measure allocator peaks including scratch. Fixed and adaptive collection windows may group only compatible equal-position requests. A length bucket may skip other offsets without changing positions.

## Acceptance

- Run deterministic CPU tests for duplicate failures, withdrawals, queue expiry while busy, pinned victims, deletion and TTL, deadlines, temporary memory and bounded bypass. Run an initial live smoke before the matrix.
- Use two repeats of 1K–16K interference, collection windows, tier and capacity sweeps, and an open-loop ramp based on the Phase 9C two-state and twelve-state cohorts. Reuse the recorded four-agent offsets, labels and withdrawals. Treat staged observations as pre-recorded inputs. Offer cold registrations independently of the labeled decision stream. Report cold operations separately.
- Count every offered decision, including withdrawals, timeouts and refusals. Report correct on-time completions per elapsed second and per offer by class, probability drift against fresh passes, near ties, actual batching, peak memory, waste, drain and recovery. Require a clean registry and no unreported errors after every run. Select a simple policy only where the measurements support it.
- Use one authorized Oregon g6.2xlarge with the existing four-hour cutoff. Estimate 25–75 minutes at $0.9776/hour, approximately $0.01–0.04 for the 220 GiB disk and IPv4, plus small private archives. Restore and verify source and data, then verify termination, root deletion and cutoff removal. Report the limits of the constructed load and non-preemptive device.
