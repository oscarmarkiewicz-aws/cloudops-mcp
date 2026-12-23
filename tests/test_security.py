import pytest

from cloudops_mcp import aws

from .conftest import REGION

pytestmark = pytest.mark.anyio


def _sg(ec2, name, port_from, port_to, cidr="0.0.0.0/0", protocol="tcp"):
    group = ec2.create_security_group(GroupName=name, Description=name)["GroupId"]
    ec2.authorize_security_group_ingress(GroupId=group, IpPermissions=[
        {"IpProtocol": protocol, "FromPort": port_from, "ToPort": port_to, "IpRanges": [{"CidrIp": cidr}]}
    ])
    return group


async def test_finds_security_issues(ec2, call_tool, monkeypatch):
    iam = aws.client("iam")
    iam.create_user(UserName="no-mfa")
    iam.create_access_key(UserName="no-mfa")
    monkeypatch.setattr("cloudops_mcp.tools.security.KEY_MAX_AGE_DAYS", -1)  # every key counts as old
    s3 = aws.client("s3")
    s3.create_bucket(Bucket="open-bucket", CreateBucketConfiguration={"LocationConstraint": REGION})
    s3.create_bucket(Bucket="closed-bucket", CreateBucketConfiguration={"LocationConstraint": REGION})
    s3.put_public_access_block(Bucket="closed-bucket", PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True,
    })
    ssh = _sg(ec2, "ssh-open", 22, 22)
    _sg(ec2, "https-open", 443, 443)
    _sg(ec2, "ssh-private", 22, 22, cidr="10.0.0.0/8")

    result = await call_tool("check_security_basics", region=REGION)

    assert result["root_account"]["root_mfa_enabled"] is False
    users = result["iam_users"]
    assert users["users_without_mfa"]["items"] == ["no-mfa"]
    old_keys = users["active_access_keys_older_than_-1_days"]["items"]
    assert old_keys[0]["user"] == "no-mfa"
    assert len(old_keys[0]["key_id_suffix"]) == 4
    buckets = result["s3_block_public_access"]
    assert buckets["buckets_without_full_block_public_access"]["items"] == ["open-bucket"]
    assert buckets["account_level_block_public_access"] is False
    open_rules = result["security_groups"][REGION]["open_to_internet"]["items"]
    assert [r["group_id"] for r in open_rules] == [ssh]
    assert open_rules[0]["ports"] == "22"


async def test_clean_account(mocked_aws, call_tool):
    iam = aws.client("iam")
    iam.create_user(UserName="with-mfa")
    serial = iam.create_virtual_mfa_device(VirtualMFADeviceName="with-mfa")["VirtualMFADevice"]["SerialNumber"]
    iam.enable_mfa_device(UserName="with-mfa", SerialNumber=serial, AuthenticationCode1="123456",
                          AuthenticationCode2="654321")
    iam.create_access_key(UserName="with-mfa")  # new key, younger than 90 days

    result = await call_tool("check_security_basics", region=REGION)

    users = result["iam_users"]
    assert users["users_without_mfa"]["count"] == 0
    assert users["active_access_keys_older_than_90_days"]["count"] == 0
    assert result["s3_block_public_access"]["buckets_total"] == 0
    assert result["security_groups"][REGION]["open_to_internet"]["count"] == 0


async def test_all_traffic_rule_is_flagged(ec2, call_tool):
    _sg(ec2, "all-open", -1, -1, protocol="-1")

    result = await call_tool("check_security_basics", region=REGION)

    rule = result["security_groups"][REGION]["open_to_internet"]["items"][0]
    assert rule["ports"] == "all"


async def test_denied_check_does_not_hide_others(mocked_aws, deny, call_tool):
    deny("iam")

    result = await call_tool("check_security_basics", region=REGION)

    assert result["root_account"]["error"] == "AccessDenied"
    assert result["iam_users"]["error"] == "AccessDenied"
    assert "buckets_total" in result["s3_block_public_access"]

