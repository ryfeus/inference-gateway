# Application infrastructure

Use the operator commands in the [lab guide](../../docs/live.md). The managed host uses a G6-compatible AMI, default VPC egress, SSM, encrypted EBS, a private S3 artifact bucket and an independent EC2 termination schedule. The storage-only configuration keeps artifacts after compute is released. See the [operator guide](../../docs/live.md) for the required state bucket, account checks, plan review and teardown.
