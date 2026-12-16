# Phase 23 · Replay the FIFO controls under continuous batching

[Contract](../plans/phase23-batching.md) · [Cost method](phase24-cost.md)

The [two-L4 run](../results/2026-12-14-l4-batching/report.md) verified 592 files, 414 groups and 44,262 logical offers. Both workers and their temporary resources were [removed within the original four-hour window](../results/2026-12-14-l4-batching/provenance.json). The Phase 15 and 19 servers already allowed eight sequences, but their client admitted one request at a time per worker. Phase 17A also limited the server to one sequence. Phase 23 permits concurrent submissions on each host with eight active sequences, 2,048 prefill tokens per step and the prior KV capacities. The production gateway remains unchanged.

## Offline

Run `make check` and `make verify`. Tests exercise admission timing, duplicate work, cancellation, late completion, refusal proof, truncation, scheduler boundaries, pricing and all paired decision rules. The existing residency tests cover holding and releasing blocks. Neither target contacts a provider.

After restoring both worker archives, keep the original source tarball alongside `trial/out` and `peer/out`. Supply each complete invocation root once. For example, set `RUN` to the private invocation directory and use the following command.

```bash
uv run --frozen --extra trial python benchmarks/batching_report.py "$RUN" \
  --tokenizer .lab/17a/tokenizer.json --dest .lab/23/reduced --tracking .lab/23/tracking
```

The reducer checks both manifests, source bytes, engine configuration, prompt identity, priming, logical attempts, exact releases, source counters and scheduled work. Keep the raw Mooncake FAST’25 window and prompts private under the [original transformation and attribution](phase17a-residency.md). Queue time runs from scheduler admission through the first scheduling decision on that host. Client delays are separate. Width counts requests with assigned tokens in one iteration. Do not call a serial trace evidence of batching.

- **A** runs 48 groups on one GPU. The other worker remains reserved. The hold reuses the isolated block-pool observer, taking one additional reference per complete hot block. Verify hashes, turnover, free counts, release and a cold reread. The installed MP connector lacked the legacy pin method. Refreshes consume time and earn no delivery credit.
- **B** runs 144 groups with one separately scored intervention each. Preserve exact cold service for the delay gate. The gate blocks only new submissions on the affected worker. Compare queue delay and computed prompt work per sweep, including the one-record-spare control.
- **C** runs 192 standard groups, 24 sustained groups and six paired process-loss controls. Only a trusted pre-dispatch refusal allows recovery on the original deadline. The primary's first emitted token signals a host watcher to stop only its serving container. An independent CPU client records the observed tokens, error and remaining time. A complete response, silent EOF or expired deadline fails the clean-error criterion. The lost worker has no final counter reading. Never infer missing work.

The replay reproduced the published CSVs and figure byte for byte. The local MLflow experiment recorded 130 finished runs. Use `serial.csv` for matched FIFO comparisons, `routing_pooled.csv` for queue and prefill totals, `classes.csv` for the original failover classes and `costs.csv` for repeat and pooled delivery and unit costs. Both reserved workers count through drain. The reducer produces a draft and a reduction record. The published report adds interpretation and independent teardown evidence. Verify cleanup before extending the [Phase 24 cost tables](../results/2026-12-14-cost/report.md).

The methodology digest for `scripts/lab` covers the launcher at the capacity retry commit `f7009da`. Use `git show f7009da:scripts/lab` to verify that historical version.

## Live operation

Verify your selected profile and account as described in the [operator guide](live.md). The signed-off scope must match `scripts/lab plan-pair phase23`. This writes a private Terraform plan and prints a four-hour estimate using the recorded December 14 Oregon rates. Check both hosts, one subnet, root disks, ephemeral IPv4, two timers and temporary networking. Stop for explicit Phase 23 approval before any apply.

After approval, use `scripts/lab provision-pair phase23` for that saved plan and `make live-phase23` for the test. The launcher requires the pinned `.lab/17a/replay.json` and existing pair. It never provisions. For interrupted collection use `python3 scripts/run_live.py --resume "$RUN/trial"` and the corresponding peer path. Never restart a partially measured cell as an independent repeat. Work stops at 207 minutes from the first provision clock. Host shutdown is set at 225 minutes and termination at 239. Do not replace workers.

If both capacity requests fail, let the apply finish or interrupt it gracefully. Reconcile Terraform with EC2 and check for late launches. Only while both slots are empty, set `TF_VAR_availability_zone` to a different zone in the approved region and repeat the plan. A retry can reuse the unchanged pair group and both original clocks. Check the six additions, zero updates and zero deletions before applying. Never move an existing worker or extend the deadline.

Verify private archives and both exit statuses promptly. Use `scripts/lab teardown` within the approval window even if collection fails. Verify removal of both instances, root volumes, schedules, timer policies, clocks and pair security group. Retain the private archive and existing shared resources. Record the observed lifetime and any incomplete evidence before publication.
