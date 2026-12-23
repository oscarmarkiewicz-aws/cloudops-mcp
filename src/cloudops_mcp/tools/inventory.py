"""Resource counts per region, plus S3 buckets (global)."""

from __future__ import annotations

from collections import Counter
from typing import Any

from cloudops_mcp.aws import client, describe_error, paginate, per_region, resolve_regions


def scan_region(region: str) -> dict[str, Any]:
    ec2 = client("ec2", region)
    reservations = paginate(ec2, "describe_instances", "Reservations")
    instance_states = Counter(i["State"]["Name"] for r in reservations for i in r["Instances"])
    volumes = paginate(ec2, "describe_volumes", "Volumes")
    nat_states = Counter(n["State"] for n in paginate(ec2, "describe_nat_gateways", "NatGateways"))

    rds = paginate(client("rds", region), "describe_db_instances", "DBInstances")
    functions = paginate(client("lambda", region), "list_functions", "Functions")
    clusters = paginate(client("ecs", region), "list_clusters", "clusterArns")
    load_balancers = paginate(client("elbv2", region), "describe_load_balancers", "LoadBalancers")

    counts: dict[str, Any] = {
        "ec2_instances": dict(instance_states),
        "ebs_volumes": {
            "count": len(volumes),
            "total_gib": sum(v["Size"] for v in volumes),
            "unattached": sum(1 for v in volumes if v["State"] == "available"),
        },
        "rds_instances": len(rds),
        "lambda_functions": len(functions),
        "ecs_clusters": len(clusters),
        "load_balancers": dict(Counter(lb.get("Type", "unknown") for lb in load_balancers)),
        "nat_gateways": {s: n for s, n in nat_states.items() if s in ("pending", "available")},
    }
    return counts


def _is_empty(counts: dict[str, Any]) -> bool:
    return not (
        counts["ec2_instances"] or counts["ebs_volumes"]["count"] or counts["rds_instances"]
        or counts["lambda_functions"] or counts["ecs_clusters"] or counts["load_balancers"]
        or counts["nat_gateways"]
    )


def get_resource_inventory(region: str) -> dict[str, Any]:
    regions = resolve_regions(region)
    results, errors = per_region(regions, scan_region)
    # for "all", keep the answer short: regions without resources are listed by name only
    by_region = {r: c for r, c in results.items() if len(regions) == 1 or not _is_empty(c)}
    report: dict[str, Any] = {"regions_scanned": len(regions), "by_region": by_region}
    if len(regions) > 1:
        report["empty_regions"] = sorted(r for r, c in results.items() if _is_empty(c))
    try:
        report["s3_buckets_global"] = len(paginate(client("s3"), "list_buckets", "Buckets"))
    except Exception as exc:  # S3 is optional for the inventory; report the error instead
        report["s3_buckets_global"] = describe_error(exc)
    if errors:
        report["region_errors"] = errors
    return report
