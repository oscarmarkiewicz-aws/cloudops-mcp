"""Idle, cost-generating resources: the seven checks from aws-cost-hygiene, per region."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from cloudops_mcp.aws import (
    ToolInputError,
    cap_list,
    client,
    paginate,
    per_region,
    resolve_regions,
    tag_value,
)

WHY = {
    "unattached_volumes": "EBS volumes are billed per provisioned GiB-month even when no instance uses them.",
    "old_snapshots": "Snapshots are billed per GiB-month of stored data and old ones pile up silently.",
    "stopped_instances": "A stopped instance has no compute cost, but its EBS volumes are still billed.",
    "unassociated_eips": "Public IPv4 addresses are billed per hour, also when not associated with anything.",
    "nat_gateways": "NAT Gateways are billed per hour while they exist, even with zero traffic.",
    "log_groups_without_retention": "Logs without a retention policy are kept forever and storage keeps growing.",
    "untagged_resources": "No tags means no owner, so nobody knows whether the resource can be deleted.",
}


def _name(resource: dict[str, Any]) -> dict[str, str]:
    name = tag_value(resource, "Name")
    return {"name": name} if name else {}


def unattached_volumes(volumes: list[dict]) -> list[dict]:
    return [
        {"id": v["VolumeId"], "size_gib": v["Size"], "type": v.get("VolumeType"), **_name(v),
         "created": v.get("CreateTime")}
        for v in volumes
        if v["State"] == "available"
    ]


def old_snapshots(snapshots: list[dict], age_days: int) -> list[dict]:
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=age_days)
    return [
        {"id": s["SnapshotId"], "size_gib": s.get("VolumeSize"), "age_days": (now - s["StartTime"]).days,
         **_name(s)}
        for s in snapshots
        if s["StartTime"] <= cutoff
    ]


def stopped_instances(instances: list[dict]) -> list[dict]:
    return [
        {"id": i["InstanceId"], "type": i.get("InstanceType"), **_name(i)}
        for i in instances
        if i["State"]["Name"] == "stopped"
    ]


def unassociated_eips(addresses: list[dict]) -> list[dict]:
    return [
        {"id": a.get("AllocationId"), "public_ip": a.get("PublicIp"), **_name(a)}
        for a in addresses
        if "AssociationId" not in a
    ]


def active_nat_gateways(nat_gateways: list[dict]) -> list[dict]:
    return [
        {"id": n["NatGatewayId"], "vpc": n.get("VpcId"), "state": n["State"], **_name(n)}
        for n in nat_gateways
        if n["State"] in ("pending", "available")
    ]


def log_groups_without_retention(log_groups: list[dict]) -> list[dict]:
    return [
        {"name": g["logGroupName"], "stored_bytes": g.get("storedBytes", 0)}
        for g in log_groups
        if "retentionInDays" not in g
    ]


def untagged(volumes: list[dict], snapshots: list[dict], instances: list[dict], addresses: list[dict]) -> list:
    ids = [v["VolumeId"] for v in volumes if not v.get("Tags")]
    ids += [s["SnapshotId"] for s in snapshots if not s.get("Tags")]
    ids += [i["InstanceId"] for i in instances if not i.get("Tags") and i["State"]["Name"] != "terminated"]
    ids += [a["AllocationId"] for a in addresses if not a.get("Tags") and a.get("AllocationId")]
    return ids


def scan_region(region: str, snapshot_age_days: int) -> dict[str, Any]:
    """Fetch the data once per region, then run every check on it. Only non-empty checks are returned."""
    ec2 = client("ec2", region)
    logs = client("logs", region)

    volumes = paginate(ec2, "describe_volumes", "Volumes")
    snapshots = paginate(ec2, "describe_snapshots", "Snapshots", OwnerIds=["self"])
    reservations = paginate(ec2, "describe_instances", "Reservations")
    instances = [i for r in reservations for i in r["Instances"]]
    addresses = ec2.describe_addresses()["Addresses"]  # this call has no paginator
    nat_gateways = paginate(ec2, "describe_nat_gateways", "NatGateways")
    log_groups = paginate(logs, "describe_log_groups", "logGroups")

    checks = {
        "unattached_volumes": unattached_volumes(volumes),
        "old_snapshots": old_snapshots(snapshots, snapshot_age_days),
        "stopped_instances": stopped_instances(instances),
        "unassociated_eips": unassociated_eips(addresses),
        "nat_gateways": active_nat_gateways(nat_gateways),
        "log_groups_without_retention": log_groups_without_retention(log_groups),
        "untagged_resources": untagged(volumes, snapshots, instances, addresses),
    }
    return {name: {"why": WHY[name], **cap_list(items)} for name, items in checks.items() if items}


def find_idle_resources(region: str, snapshot_age_days: int) -> dict[str, Any]:
    if snapshot_age_days < 0:
        raise ToolInputError("snapshot_age_days must be 0 or more.")
    regions = resolve_regions(region)
    results, errors = per_region(regions, lambda r: scan_region(r, snapshot_age_days))
    findings = {r: f for r, f in results.items() if f}
    total = sum(f["count"] for checks in findings.values() for f in checks.values())
    report: dict[str, Any] = {
        "scanned_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "regions_scanned": len(regions),
        "total_findings": total,
        "findings_by_region": findings,
    }
    if not findings:
        report["summary"] = "No idle or forgotten resources found."
    if errors:
        report["region_errors"] = errors
    return report
