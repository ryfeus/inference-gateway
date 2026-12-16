variable "region" {
  type    = string
  default = "us-west-2"
}
variable "account" { type = string }
variable "create_host" {
  type    = bool
  default = false
}
variable "scale_trial" {
  description = "Select the single L40S worker."
  type        = bool
  default     = false
}
variable "paired_trial" {
  description = "Add one decoder peer to a same-zone trial."
  type        = bool
  default     = false
}
variable "validation_trial" {
  description = "Add three isolated validation workers to the Phase 22 pair."
  type        = bool
  default     = false
}
variable "stopped_workers" {
  description = "Already stopped Phase 22 hosts have relinquished their ephemeral public IPv4."
  type        = set(string)
  default     = []
}
variable "deferred_workers" {
  description = "Leave original validation clocks in place while isolated hosts await capacity."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for k in var.deferred_workers : contains(["check0", "check1", "check2"], k)])
    error_message = "Only unfilled independent requests can be deferred."
  }
}
variable "validation_zones" {
  description = "Optional placement for independent Phase 22 hosts when the pair zone is full."
  type        = map(string)
  default     = {}
  validation {
    condition     = alltrue([for k, v in var.validation_zones : contains(["check0", "check1", "check2"], k) && (v == "" || startswith(v, var.region))])
    error_message = "Only independent Phase 22 workers may use an alternate zone in the same region."
  }
}
variable "ami_name" {
  type    = string
  default = "Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 24.04) 20261208"
}
variable "availability_zone" {
  description = "Preferred zone in the default VPC. An empty string lets EC2 select a default subnet with capacity."
  type        = string
  default     = "us-west-2a"
}
provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account]
  # Return capacity failures to the operator before the bounded collection window closes.
  max_retries = var.validation_trial ? 4 : null
  default_tags { tags = { Project = "inference-gateway-oss" } }
}
locals {
  prefix    = "inference-gateway-oss"
  paired    = var.create_host && var.paired_trial
  pair_keys = toset(["trial", "peer"])
  isolated  = local.paired && var.validation_trial ? toset(["check0", "check1", "check2"]) : toset([])
  active    = setsubtract(local.hosts, var.deferred_workers)
  hosts     = var.create_host ? (local.paired ? setunion(local.pair_keys, local.isolated) : toset(["trial"])) : toset([])
}
data "aws_vpc" "default" { default = true }
data "aws_subnet" "lab" {
  count             = var.availability_zone == "" ? 0 : 1
  vpc_id            = data.aws_vpc.default.id
  availability_zone = var.availability_zone
  default_for_az    = true
}
data "aws_subnet" "isolated" {
  for_each          = { for k, v in var.validation_zones : k => v if contains(local.isolated, k) && v != "" }
  vpc_id            = data.aws_vpc.default.id
  availability_zone = each.value
  default_for_az    = true
}
data "aws_ami" "gpu" {
  owners      = ["amazon"]
  most_recent = true
  filter {
    name   = "name"
    values = [var.ami_name]
  }
}
resource "aws_s3_bucket" "artifacts" {
  bucket_prefix = "inference-gateway-oss-artifacts-"
  lifecycle { prevent_destroy = true }
}
resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_security_group" "host" {
  name_prefix = "${local.prefix}-"
  vpc_id      = data.aws_vpc.default.id
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_security_group" "pair" {
  count       = local.paired ? 1 : 0
  name_prefix = "${local.prefix}-pair-"
  vpc_id      = data.aws_vpc.default.id
  ingress {
    description = "Pair-only HTTP, KV handshake and UCX TCP listeners"
    protocol    = "tcp"
    from_port   = 1024
    to_port     = 65535
    self        = true
  }
}
resource "aws_iam_role" "host" {
  name_prefix        = "${local.prefix}-"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" } }] })
}
resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.host.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
resource "aws_iam_role_policy" "artifacts" {
  role = aws_iam_role.host.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.artifacts.arn },
    { Effect = "Allow", Action = "s3:GetObject", Resource = "${aws_s3_bucket.artifacts.arn}/source/*" },
    { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"], Resource = "${aws_s3_bucket.artifacts.arn}/runs/*" }
  ] })
}
resource "aws_iam_instance_profile" "host" {
  name_prefix = "${local.prefix}-"
  role        = aws_iam_role.host.name
}
resource "time_static" "start" {
  for_each = local.hosts
}
resource "aws_instance" "host" {
  for_each                             = local.active
  ami                                  = data.aws_ami.gpu.id
  instance_type                        = var.scale_trial ? "g6e.2xlarge" : "g6.2xlarge"
  subnet_id                            = lookup(var.validation_zones, each.key, var.availability_zone) == "" ? null : try(data.aws_subnet.isolated[each.key].id, one(data.aws_subnet.lab[*].id))
  vpc_security_group_ids               = concat([aws_security_group.host.id], contains(local.isolated, each.key) ? [] : aws_security_group.pair[*].id)
  iam_instance_profile                 = aws_iam_instance_profile.host.name
  associate_public_ip_address          = !(var.validation_trial && contains(var.stopped_workers, each.key))
  instance_initiated_shutdown_behavior = "terminate"
  lifecycle {
    precondition {
      condition     = !var.scale_trial || (!var.paired_trial && !var.validation_trial && var.region == "us-west-2")
      error_message = "The L40S worker must run alone in Oregon."
    }
    precondition {
      condition     = !local.paired || var.availability_zone != ""
      error_message = "The paired trial requires one explicit zone."
    }
    precondition {
      condition     = timecmp(timeadd(time_static.start[each.key].rfc3339, "235m"), timestamp()) > 0
      error_message = "This trial deadline has passed. Release the previous trial before provisioning another."
    }
  }
  metadata_options { http_tokens = "required" }
  root_block_device {
    volume_size           = 220
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }
  user_data  = <<-BOOT
    #!/bin/bash
    shutdown -P +225 'Inference trial time limit'
    systemctl enable --now docker
  BOOT
  tags       = { Name = local.prefix }
  depends_on = [aws_iam_role_policy_attachment.ssm, aws_iam_role_policy.artifacts]
}
resource "aws_iam_role" "timer" {
  name_prefix        = "${local.prefix}-timer-"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "scheduler.amazonaws.com" }, Condition = { StringEquals = { "aws:SourceAccount" = var.account } } }] })
}
resource "aws_iam_role_policy" "timer" {
  for_each = local.active
  role     = aws_iam_role.timer.id
  policy   = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = "ec2:TerminateInstances", Resource = aws_instance.host[each.key].arn }] })
}
resource "aws_scheduler_schedule" "cutoff" {
  for_each            = local.active
  name                = each.key == "trial" ? "${local.prefix}-cutoff" : "${local.prefix}-${each.key}-cutoff"
  schedule_expression = "at(${formatdate("YYYY-MM-DD'T'hh:mm:ss", timeadd(time_static.start[each.key].rfc3339, "239m"))})"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = "arn:aws:scheduler:::aws-sdk:ec2:terminateInstances"
    role_arn = aws_iam_role.timer.arn
    input    = jsonencode({ InstanceIds = [aws_instance.host[each.key].id] })
  }
  depends_on = [aws_iam_role_policy.timer]
}
output "instance_id" { value = try(aws_instance.host["trial"].id, null) }
output "scale_start" { value = var.create_host && var.scale_trial ? time_static.start["trial"].rfc3339 : null }
output "pair" {
  value = local.paired ? { for key, host in aws_instance.host : key => {
    instance = host.id, address = host.private_ip, start = time_static.start[key].rfc3339
  } if contains(local.pair_keys, key) } : null
  sensitive = true
}
output "validation" {
  value = length(local.isolated) > 0 ? { for key in setsubtract(local.isolated, var.deferred_workers) : key => {
    instance = aws_instance.host[key].id, start = time_static.start[key].rfc3339
  } } : null
  sensitive = true
}
output "artifact_bucket" { value = aws_s3_bucket.artifacts.id }
