# Run an optional AWS GPU experiment

The [course](../README.md) runs locally. Use this guide only to collect **new measurements at your expense**. The published numbers came from the original deployments. The public wrapper and state layout have been tested offline only.

## Before spending money

Use a dedicated AWS account or isolated lab environment in Oregon (`us-west-2`). Review your quota, availability zone, current prices and maximum cost. Agree on instance type, count, duration and cleanup with the account owner. Use a single operator per state. Stop if any planned change touches unrelated resources.

Install Python 3.12, uv, AWS CLI v2, the Session Manager plugin, Terraform 1.10+, bash, jq and Docker Compose. Run `make setup` and `make verify`. A default VPC with an internet-connected default subnet, available GPU capacity and the pinned Amazon GPU AMI are required. Check the [resource declarations](../infra/app/main.tf) for permissions and the image name. Changes to the image or zone can change the result.

Supply **your own existing private S3 state bucket in Oregon**. Use versioning, encryption and blocked public access. Restrict access to trusted operators. Allow listing the bucket and reading and writing the state and its lock, including deleting the lock. The fixed key is `inference-gateway-oss/lab/terraform.tfstate`. Use a fresh bucket or confirm this key is unused before a first run. Never share a state key between deployments. The artifact bucket is created separately.

```bash
export AWS_REGION=us-west-2
export AWS_PROFILE='<your profile>'
export LAB_STATE_BUCKET='<your state bucket>'
aws sso login --profile "$AWS_PROFILE"  # for SSO profiles
aws sts get-caller-identity --profile "$AWS_PROFILE"
```

Check the identity privately. Supply `LAB_ACCOUNT_ID` in the shell when the profile lacks a configured SSO account. Keep the same account, profile, region and state bucket through cleanup. Clear stale AWS environment credentials before signing in. Never store credentials or state in the checkout. Terraform initialization uses the selected profile and bucket. The wrapper verifies the account before operating.

## Initialize storage

Run `scripts/lab plan-storage` on the empty state. Review the artifact bucket, roles, instance profile and security group. Confirm there are no workers. Only then run `scripts/lab storage`. These resources persist across trials. Complete this step before the pair and scale validators, which expect an existing storage configuration. Do not run a storage-only plan during an active experiment.

## Choose one trial

The following commands are separate steps. Inspect each plan before provisioning. Provision and teardown commands apply changes. Check the recorded instance type and count, encrypted 220 GiB gp3 root disks, termination on shutdown and independent cutoff schedules. Check that only members of the temporary pair can reach the paired listeners. Keep plans, addresses, IDs, raw prompts and credentials out of issue reports.

| Hardware | Plan | Provision | Example after provisioning |
|---|---|---|---|
| One L4 | `scripts/lab plan` | `scripts/lab provision` | `make live` for the baseline |
| Two L4s in one zone | `scripts/lab plan-pair` | `scripts/lab provision-pair` | [Split inference](phase14-disaggregation.md) |
| Two L4s with batching | `scripts/lab plan-pair phase23` | `scripts/lab provision-pair phase23` | [Prepare inputs before provisioning](phase23-batching.md) |
| Two paired and three independent L4s | `scripts/lab plan-pair phase22` | `scripts/lab provision-pair phase22` | [Validation procedure](phase22-validation.md) |
| One L40S | `scripts/lab plan-scale` | `scripts/lab provision-scale` | [Larger checkpoint](phase26-scale.md) |

The original Oregon estimates used $0.9776/hour for a `g6.2xlarge` and $2.24208/hour for a `g6e.2xlarge`. At the December 2026 reference rates, four hours including root disks and public IPv4 were about $4.03 per L4 and $9.09 for the L40S. Multiply by the number of hosts. Add retained storage, requests, network and any other charges. These are historical estimates. Confirm current prices independently. [Rate basis](../results/2026-12-14-l4-validation/provenance.json) · [Scale method](../plans/phase26-scale.md)

The host initiates shutdown at 225 minutes after boot. The independent schedule targets minute 239 from the Terraform start. Some runners stop work earlier. Never rely solely on the timers. A failed apply can leave billable resources. Inspect state and reconcile it with AWS before retrying. Keep original clocks and release resources promptly even on failure.

## Collect and clean up

1. Use the relevant guide for model access, workload preparation and the live command. The runner stages a checksummed source archive, uses SSM and a GPU lock, and writes local invocation records under ignored `.lab/`. Selected scheduling trials use a local client over SSM.
2. For the Phase 4 and 5 local scheduling client, resume completed groups with `uv run --frozen --extra trial python scripts/run_scheduling.py "$(scripts/lab id)" "$(scripts/lab bucket)" --resume "$RUN"`, adding `--overload` for Phase 5. For a disconnected SSM collector, use `python3 scripts/run_live.py --resume "$RUN"` with the original invocation directory. For a pair, resume `"$RUN/trial"` and `"$RUN/peer"` separately. Check both exit codes, downloaded manifests and planned group counts. Preserve failures. Never resubmit merely to reconnect.
3. Review `scripts/lab plan-teardown`, then run `scripts/lab teardown`. Check EC2 termination, root disk deletion and removal of the temporary schedules, policies, pair group and clocks. Verify this independently in the account. Check for remaining resources after partial failures as well.
4. Teardown retains the protected private artifact bucket, baseline identity and networking resources and remote state. Retained data can incur charges. Review retention and use your account's approved cleanup process when retiring the lab. The wrapper does not empty buckets. An externally supplied `LAB_INSTANCE_ID` has its own lifecycle and remains the owner's responsibility.

## Measurement rules

Preserve scheduled release, first token, token two, completion, class and withdrawal clocks. Score all offers including refusals, failed attempts and partial responses. Count useful responses per elapsed second through drain. Publish the matched controls, workloads, model revisions, uncertainty and limitations with any new conclusions. Follow the [replay reference](replay.md) to reduce your own archives.
