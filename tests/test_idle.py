import pytest

from cloudops_mcp import aws

from .conftest import REGION

pytestmark = pytest.mark.anyio


def _tag(key, value):
    return [{"ResourceType": "volume", "Tags": [{"Key": key, "Value": value}]}]


async def test_finds_idle_resources(ec2, call_tool):
    ec2.create_volume(Size=1, AvailabilityZone=f"{REGION}a", VolumeType="gp3",
                      TagSpecifications=_tag("Project", "cloudops-mcp-demo"))
    untagged = ec2.create_volume(Size=2, AvailabilityZone=f"{REGION}a")
    ec2.create_snapshot(VolumeId=untagged["VolumeId"])
    allocation = ec2.allocate_address(Domain="vpc")
    instance = ec2.run_instances(ImageId="ami-12c6146b", MinCount=1, MaxCount=1)["Instances"][0]
    ec2.stop_instances(InstanceIds=[instance["InstanceId"]])
    aws.client("logs", REGION).create_log_group(logGroupName="/demo/no-retention")

    result = await call_tool("find_idle_resources", region=REGION, snapshot_age_days=0)

    findings = result["findings_by_region"][REGION]
    assert findings["unattached_volumes"]["count"] == 2
    assert {v["size_gib"] for v in findings["unattached_volumes"]["items"]} == {1, 2}
    assert findings["unassociated_eips"]["items"][0]["id"] == allocation["AllocationId"]
    assert findings["stopped_instances"]["items"][0]["id"] == instance["InstanceId"]
    assert findings["old_snapshots"]["count"] == 1
    assert findings["log_groups_without_retention"]["items"][0]["name"] == "/demo/no-retention"
    assert untagged["VolumeId"] in findings["untagged_resources"]["items"]
    assert "billed" in findings["unattached_volumes"]["why"]
    assert result["total_findings"] >= 6


async def test_snapshot_age_threshold(ec2, call_tool):
    volume = ec2.create_volume(Size=1, AvailabilityZone=f"{REGION}a")
    ec2.create_snapshot(VolumeId=volume["VolumeId"])

    result = await call_tool("find_idle_resources", region=REGION, snapshot_age_days=30)

    assert "old_snapshots" not in result["findings_by_region"][REGION]


async def test_empty_account(mocked_aws, call_tool):
    result = await call_tool("find_idle_resources", region=REGION)

    assert result["total_findings"] == 0
    assert result["findings_by_region"] == {}
    assert result["summary"] == "No idle or forgotten resources found."


async def test_all_regions(mocked_aws, call_tool):
    aws.client("ec2", "us-east-1").allocate_address(Domain="vpc")

    result = await call_tool("find_idle_resources", region="all")

    assert result["regions_scanned"] > 1
    assert list(result["findings_by_region"]) == ["us-east-1"]


async def test_output_list_is_capped(ec2, call_tool, monkeypatch):
    monkeypatch.setattr(aws, "MAX_ITEMS", 3)
    for _ in range(5):
        ec2.create_volume(Size=1, AvailabilityZone=f"{REGION}a")

    result = await call_tool("find_idle_resources", region=REGION)

    volumes = result["findings_by_region"][REGION]["unattached_volumes"]
    assert volumes["count"] == 5
    assert len(volumes["items"]) == 3
    assert volumes["omitted"] == 2


async def test_access_denied_is_reported_per_region(mocked_aws, deny, call_tool):
    deny("ec2")

    result = await call_tool("find_idle_resources", region=REGION)

    error = result["region_errors"][0]
    assert error["region"] == REGION
    assert error["error"] == "AccessDenied"
    assert "read-only role" in error["hint"]


async def test_invalid_region(mocked_aws, call_tool):
    result = await call_tool("find_idle_resources", region="mars-1")

    assert result["error"] == "InvalidInput"


async def test_missing_profile(mocked_aws, call_tool, monkeypatch):
    monkeypatch.setenv("AWS_PROFILE", "does-not-exist")
    aws.get_session.cache_clear()

    result = await call_tool("find_idle_resources", region=REGION)

    assert result["error"] == "ProfileNotFound"


def test_large_output_stays_valid_json(monkeypatch):
    import json

    monkeypatch.setattr(aws, "MAX_OUTPUT_CHARS", 500)
    data = {"items": [{"id": f"vol-{i:04d}", "size_gib": 1} for i in range(200)]}

    text = aws.to_text(data)

    parsed = json.loads(text)
    assert len(text) <= 500
    assert "more not shown" in parsed["items"][-1]
