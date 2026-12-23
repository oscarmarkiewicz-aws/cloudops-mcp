"""Basic security checks: root MFA, IAM users and keys, S3 Block Public Access, open security groups."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from botocore.exceptions import ClientError

from cloudops_mcp.aws import cap_list, client, describe_error, paginate, per_region, resolve_regions

KEY_MAX_AGE_DAYS = 90
ALLOWED_PUBLIC_PORTS = {80, 443}
MAX_BUCKETS = 100
OPEN_CIDRS = {"0.0.0.0/0", "::/0"}
BPA_FLAGS = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")


def check_root() -> dict[str, Any]:
    summary = client("iam").get_account_summary()["SummaryMap"]
    return {
        "root_mfa_enabled": summary.get("AccountMFAEnabled") == 1,
        "root_access_keys_present": summary.get("AccountAccessKeysPresent", 0) > 0,
    }


def check_iam_users() -> dict[str, Any]:
    iam = client("iam")
    now = datetime.now(UTC)
    users = paginate(iam, "list_users", "Users")
    without_mfa: list[str] = []
    old_keys: list[dict[str, Any]] = []
    for user in users:
        name = user["UserName"]
        if not paginate(iam, "list_mfa_devices", "MFADevices", UserName=name):
            without_mfa.append(name)
        for key in paginate(iam, "list_access_keys", "AccessKeyMetadata", UserName=name):
            age = (now - key["CreateDate"]).days
            if key["Status"] == "Active" and age > KEY_MAX_AGE_DAYS:
                # only the last 4 characters of the key ID, the model does not need the full ID
                old_keys.append({"user": name, "key_id_suffix": key["AccessKeyId"][-4:], "age_days": age})
    return {
        "users_total": len(users),
        "users_without_mfa": cap_list(without_mfa),
        f"active_access_keys_older_than_{KEY_MAX_AGE_DAYS}_days": cap_list(old_keys),
    }


def _fully_blocked(config: dict[str, Any]) -> bool:
    return all(config.get(flag) for flag in BPA_FLAGS)


def check_s3_public_access() -> dict[str, Any]:
    account_id = client("sts").get_caller_identity()["Account"]  # needed for the call, never returned
    try:
        account_cfg = client("s3control").get_public_access_block(AccountId=account_id)
        account_blocked = _fully_blocked(account_cfg["PublicAccessBlockConfiguration"])
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchPublicAccessBlockConfiguration":
            raise
        account_blocked = False

    s3 = client("s3")
    buckets = [b["Name"] for b in paginate(s3, "list_buckets", "Buckets")]
    not_blocked: list[str] = []
    errors: list[dict[str, str]] = []
    for name in buckets[:MAX_BUCKETS]:
        try:
            cfg = s3.get_public_access_block(Bucket=name)["PublicAccessBlockConfiguration"]
            if not _fully_blocked(cfg):
                not_blocked.append(name)
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchPublicAccessBlockConfiguration":
                not_blocked.append(name)
            else:
                errors.append({"bucket": name, **describe_error(exc)})
    result: dict[str, Any] = {
        "account_level_block_public_access": account_blocked,
        "buckets_total": len(buckets),
        "buckets_without_full_block_public_access": cap_list(not_blocked),
    }
    if account_blocked and not_blocked:
        result["note"] = "Account-level Block Public Access is on, so these buckets are still protected."
    if len(buckets) > MAX_BUCKETS:
        result["buckets_not_checked"] = len(buckets) - MAX_BUCKETS
    if errors:
        result["bucket_errors"] = errors
    return result


def _ports(rule: dict[str, Any]) -> str:
    if rule.get("IpProtocol") == "-1":
        return "all"
    start, end = rule.get("FromPort"), rule.get("ToPort")
    return str(start) if start == end else f"{start}-{end}"


def _is_allowed(rule: dict[str, Any]) -> bool:
    """Only a TCP rule for exactly port 80 or exactly port 443 counts as an expected public rule."""
    return (
        rule.get("IpProtocol") == "tcp"
        and rule.get("FromPort") == rule.get("ToPort")
        and rule.get("FromPort") in ALLOWED_PUBLIC_PORTS
    )


def scan_security_groups(region: str) -> dict[str, Any]:
    groups = paginate(client("ec2", region), "describe_security_groups", "SecurityGroups")
    open_rules: list[dict[str, Any]] = []
    for group in groups:
        for rule in group.get("IpPermissions", []):
            cidrs = {r["CidrIp"] for r in rule.get("IpRanges", [])}
            cidrs |= {r["CidrIpv6"] for r in rule.get("Ipv6Ranges", [])}
            open_to = sorted(cidrs & OPEN_CIDRS)
            if open_to and not _is_allowed(rule):
                open_rules.append({
                    "group_id": group["GroupId"],
                    "group_name": group.get("GroupName"),
                    "protocol": rule.get("IpProtocol"),
                    "ports": _ports(rule),
                    "open_to": open_to,
                })
    return {"security_groups_total": len(groups), "open_to_internet": cap_list(open_rules)}


def _section(func: Any) -> dict[str, Any]:
    """Run one check; a missing permission for one check must not hide the others."""
    try:
        return func()
    except Exception as exc:
        return describe_error(exc)


def check_security_basics(region: str) -> dict[str, Any]:
    regions = resolve_regions(region)
    sg_results, sg_errors = per_region(regions, scan_security_groups)
    report: dict[str, Any] = {
        "root_account": _section(check_root),
        "iam_users": _section(check_iam_users),
        "s3_block_public_access": _section(check_s3_public_access),
        "security_groups": {r: v for r, v in sg_results.items() if len(regions) == 1 or v["open_to_internet"]["count"]},
        "rules": f"Security groups: inbound from 0.0.0.0/0 or ::/0 on anything but TCP 80/443. "
                 f"Access keys: active and older than {KEY_MAX_AGE_DAYS} days.",
    }
    if sg_errors:
        report["region_errors"] = sg_errors
    return report
