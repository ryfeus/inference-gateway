"""Only print non-identifying Phase 23 plan totals. Read Terraform JSON on stdin."""

import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

RATES = Path("results/2026-12-14-l4-validation/provenance.json")
EXPECTED = {
    ("aws_instance", "host"): 2,
    ("time_static", "start"): 2,
    ("aws_security_group", "pair"): 1,
    ("aws_iam_role_policy", "timer"): 2,
    ("aws_scheduler_schedule", "cutoff"): 2,
}


def estimate(plan):
    if plan["variables"]["region"]["value"] != "us-west-2":
        raise ValueError("Phase 23 requires Oregon")
    # A capacity failure may leave both original clocks and the pair group
    # without any workers. Never move a host or reset either clock on retry.
    kept = [
        r
        for r in plan["resource_changes"]
        if r["mode"] == "managed"
        and r["change"]["actions"] == ["no-op"]
        and (r["type"], r["name"]) in EXPECTED
    ]
    expected = EXPECTED.copy()
    if kept:
        clocks = [r for r in kept if r["type"] == "time_static"]
        if (
            len(kept) != 3
            or len(clocks) != 2
            or {r["index"] for r in clocks} != {"trial", "peer"}
            or sum(r["type"] == "aws_security_group" for r in kept) != 1
            or not all(
                r["change"]["before"]["rfc3339"] == r["change"]["after"]["rfc3339"] for r in clocks
            )
        ):
            raise ValueError("Unexpected partial deployment")
        del expected["time_static", "start"]
        del expected["aws_security_group", "pair"]
    changes = [
        r
        for r in plan["resource_changes"]
        if r["mode"] == "managed" and r["change"]["actions"] != ["no-op"]
    ]
    if (
        any(r["change"]["actions"] != ["create"] for r in changes)
        or Counter((r["type"], r["name"]) for r in changes) != expected
    ):
        raise ValueError("Review unexpected resource changes")
    hosts = [r["change"]["after"] for r in changes if r["type"] == "aws_instance"]
    if not hosts[0].get("subnet_id") or hosts[0]["subnet_id"] != hosts[1]["subnet_id"]:
        raise ValueError("Expected a single subnet")
    for host in hosts:
        (disk,) = host["root_block_device"]
        if not (
            host["instance_type"] == "g6.2xlarge"
            and host["associate_public_ip_address"]
            and disk["volume_size"] == 220
            and disk["volume_type"] == "gp3"
            and disk["delete_on_termination"]
            and disk["encrypted"]
        ):
            raise ValueError("Unexpected worker configuration")
    basis = json.loads(RATES.read_bytes())["cost"]["basis"]
    if not all(s in basis for s in ("$0.9776", "$0.005", "$0.08", "220 GiB", "720 hours")):
        raise ValueError("Check Oregon rates")
    hours = 4 * len(hosts)
    ec2 = hours * Decimal("0.9776")
    ebs = hours * 220 * Decimal("0.08") / 720
    ipv4 = hours * Decimal("0.005")
    return (
        f"Phase 23 in us-west-2, {len(hosts)} g6.2xlarge workers, "
        f"{len(changes) - len(hosts)} new supporting resources, {len(kept)} retained. "
        "Original four-hour ceiling. "
        f"EC2 ${ec2:.4f}, gp3 ${ebs:.4f}, IPv4 ${ipv4:.4f}, total ${ec2 + ebs + ipv4:.2f} "
        "plus private archive charges. Rates from December 14 Phase 22 provenance."
    )


if __name__ == "__main__":
    print(estimate(json.load(sys.stdin)))
