"""Validate the single L40S plan and print only the scoped cost estimate."""

import json
import sys
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

EXPECTED = {
    ("aws_instance", "host"),
    ("time_static", "start"),
    ("aws_iam_role_policy", "timer"),
    ("aws_scheduler_schedule", "cutoff"),
}


def estimate(plan):
    variables = {k: v["value"] for k, v in plan["variables"].items()}
    if (
        variables["region"] != "us-west-2"
        or not variables["scale_trial"]
        or not variables["create_host"]
        or variables["paired_trial"]
        or variables["validation_trial"]
    ):
        raise ValueError("Expected the Oregon single-worker scale trial")
    resources = [
        r
        for r in plan["resource_changes"]
        if r["mode"] == "managed"
        and (r["change"]["actions"] != ["no-op"] or (r["type"], r["name"]) in EXPECTED)
    ]

    def permitted(r):
        if r.get("index") != "trial":
            return False
        return r["change"]["actions"] == ["create"]

    if (
        len(resources) != 4
        or {(r["type"], r["name"]) for r in resources} != EXPECTED
        or not all(permitted(r) for r in resources)
    ):
        raise ValueError("Review unexpected resource changes")
    host = next(r["change"]["after"] for r in resources if r["type"] == "aws_instance")
    (disk,) = host["root_block_device"]
    if not (
        host["instance_type"] == "g6e.2xlarge"
        and host["instance_initiated_shutdown_behavior"] == "terminate"
        and host["associate_public_ip_address"]
        and disk["volume_size"] == 220
        and disk["volume_type"] == "gp3"
        and disk["delete_on_termination"]
        and disk["encrypted"]
    ):
        raise ValueError("Unexpected worker configuration")
    basis = json.loads(Path("results/2026-12-14-l4-validation/provenance.json").read_bytes())[
        "cost"
    ]["basis"]
    if not all(term in basis for term in ("$0.005", "$0.08", "220 GiB", "720 hours")):
        raise ValueError("Review storage or public IP prices")
    gpu = Decimal("2.24208") * 4
    disk = Decimal("0.08") * 220 * 4 / 720
    ip = Decimal("0.005") * 4
    cap = (gpu + disk + ip).quantize(Decimal(".01"), rounding=ROUND_CEILING)
    return (
        "Phase 26 in us-west-2, one g6e.2xlarge and three supporting resources for four hours. "
        f"EC2 ${gpu}, gp3 ${disk:.5f}, IPv4 ${ip}, total ${cap} "
        "plus archive charges. Oregon December 14 rates."
    )


if __name__ == "__main__":
    print(estimate(json.load(sys.stdin)))
