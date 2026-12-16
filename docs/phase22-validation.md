# Phase 22 · Reproducing the hardware validation

[Results](../results/2026-12-14-l4-validation/report.md) · [Experiment design](../plans/phase22-validation.md) · [Decision predictor](../benchmarks/tail_model.py) · [Arrival schedules](../benchmarks/arrival_trial.py) · [Planning sensitivity](../benchmarks/validation_planning.py)

## Before provisioning

Run `make check` and `make verify` locally. The verification suite uses loopback sockets. The new tests regenerate the exact Phase 18 held-out class order, token hashes, opening times and output sizes and check movement accounting. Review the [shared protocol](live.md) and [live procedure](live.md). Obtain separate approval for each new paid experiment. Use a verified profile and an approved Oregon availability zone with a default subnet for the gateway pair. The independent workers can use other default subnets in the same region.

```bash
export AWS_REGION=us-west-2 AWS_SDK_LOAD_CONFIG=1
scripts/lab plan-pair phase22
```

An empty worker pool adds five instances, five time anchors, five termination schedules, five target policies and one temporary group. Check for unexpected infrastructure changes. After approval, run `scripts/lab provision-pair phase22`. Inspect the sensitive Terraform pair and validation outputs privately. Verify unique workers, same-zone placement for the pair, five encrypted delete-on-termination volumes, pair-only ingress and each enabled schedule targeting its own host at the original start plus 239 minutes. The worker initiates shutdown at 225 minutes. The collection budget stops work at 207 minutes.

If a zone has no capacity, wait for the Terraform apply to finish or interrupt it gracefully and reconcile state against EC2. Only change `TF_VAR_availability_zone` for the entire trial when zero workers exist. Replan before retrying and preserve all original time anchors. Do not recreate a worker to extend its deadline.

When Terraform reports a partial launch, keep the existing subnet for each running worker. Use the optional `TF_VAR_validation_zones` map to change placement for **missing independent workers only**. Set the pair zone to the original value. Keep the original time limits. The final successful placements used these settings.

```bash
export TF_VAR_availability_zone=us-west-2d
export TF_VAR_validation_zones='{"check0":"","check2":""}'
scripts/lab plan-phase22-resume
```

Inspect every planned addition. Reject replacements and changes to any existing clock or host. An empty string in the zone map asks EC2 to pick an Oregon default subnet. If independent requests are still pending, set `TF_VAR_deferred_workers` to a JSON array of the missing names while completing the schedules for the workers already running. Recheck that the plan only adds their timer resources. Unset this variable and repeat the add-only plan for outstanding workers once the first jobs are underway. After checking each saved plan, use `scripts/lab resume-phase22`. The recovery command requires five unchanged time anchors and permits only additional workers, cutoff schedules and their target policies. Recheck each timer, disk and placement before dispatch.

If a previously verified worker has been stopped to save compute, confirm its EC2 state and released public address. Include only those stopped roles in the JSON array `TF_VAR_stopped_workers` before replanning. This keeps Terraform from trying to replace the instance to recover its ephemeral address. Do not use this option for new hosts. The run used three hosts in the pair zone, stopped verified workers in stages and placed the other two independently in a second Oregon zone.

## Dispatch and collect

Run the following commands from the repository root, each in its own terminal, staggering Terraform initialization. Keep the output of each runner and its invocation directories private under `.lab/`.

```bash
scripts/lab live-phase22 pair
scripts/lab live-phase22 check0
scripts/lab live-phase22 check1
scripts/lab live-phase22 check2
```

The pair uses the original Phase 21 engine configuration. Its runs are named `arrivals-0` through `arrivals-2`. Each includes two warm-up waves outside scoring. The three independent workers use the original decision backend with peak offsets of 5, 15 and 30 ms respectively, followed by the model moves and capacity replay. The single-worker Qwen server uses the Phase 5 input shape, BF16, eight sequences, a 2,048-token iteration budget, native prefix caching and an 18,432-token context. All hosts use pinned revisions from `serving/models.env`.

Resume a disconnected collector using `python3 scripts/run_live.py --resume "$FOLDER"` where the folder contains its original invocation file. For the pair resume the trial and peer separately. Check remote status before any new dispatch. Preserve failed evidence. Only missing cells may be retried on the same hosts in the remaining work window. For the paired client append the missing cell names. Independent workers also accept `--section tail` or `--section service`. Retain separate manifests for any partial runs.

Verify the downloaded source archives against the invocation digests and frozen files, all five SHA256SUMS inventories, worker exit codes and expected trial counts. Recheck the account and run `scripts/lab teardown` promptly. Confirm five terminated instances and zero remaining trial disks, schedules, target policies and temporary groups. Keep private storage and reusable lab roles.

## Offline analysis

With each argument pointing to its restored worker output directory, run the analysis with the same checkout used for the trial.

```bash
uv run --frozen python benchmarks/validation_report.py .lab/22/replay .lab/22/derived \
  "$TRIAL" "$PEER" "$CHECK0" "$CHECK1" "$CHECK2"
uv run --frozen --extra trial python benchmarks/validation_figure.py .lab/22/replay
```

The decision audit verifies agreement against fresh full-pass references, admitted and executed jobs, and the frozen schedule. Read the simultaneous and shifted predictions separately. The observed-order prediction uses hindsight. Keep all roles distinct and do not pool requests as independent observations of a wave.

The arrival replay uses only gate-free forwarding and direct access. Subtract the scheduled release time of each request before comparing paths. Pair by repeat, block, span and request index. Count a stream toward its class deadline only when both first-token and completion bounds hold. Prompt and completion counts establish stream integrity. Greedy token agreement is a separate measure.

Planning replays keep the original training and all other service cells fixed. Compare the unchanged score, measured delay alone and two variants with the one-worker interactive cell replaced. The retained variant repeats the identical prompt set immediately. It represents high reuse. Transition times include shutdown and startup with local weights, ending at the first successful health poll. They exclude staging, queue draining and first inference. Round the maximum across both directions up to a whole planning interval.
