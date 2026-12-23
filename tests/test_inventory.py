import pytest

from cloudops_mcp import aws

from .conftest import REGION

pytestmark = pytest.mark.anyio


async def test_counts_resources(ec2, call_tool):
    ec2.run_instances(ImageId="ami-12c6146b", MinCount=2, MaxCount=2)
    ec2.create_volume(Size=4, AvailabilityZone=f"{REGION}a")
    aws.client("ecs", REGION).create_cluster(clusterName="demo")
    aws.client("rds", REGION).create_db_instance(
        DBInstanceIdentifier="demo-db", DBInstanceClass="db.t4g.micro", Engine="postgres",
        MasterUsername="demo", MasterUserPassword="not-a-real-password", AllocatedStorage=20,
    )
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnets = [ec2.create_subnet(VpcId=vpc, CidrBlock=f"10.0.{i}.0/24", AvailabilityZone=f"{REGION}{az}")
               ["Subnet"]["SubnetId"] for i, az in ((1, "a"), (2, "b"))]
    aws.client("elbv2", REGION).create_load_balancer(Name="demo-alb", Subnets=subnets)
    aws.client("s3").create_bucket(Bucket="demo-bucket", CreateBucketConfiguration={"LocationConstraint": REGION})

    result = await call_tool("get_resource_inventory", region=REGION)

    counts = result["by_region"][REGION]
    assert counts["ec2_instances"] == {"running": 2}
    assert counts["ebs_volumes"]["unattached"] == 1
    assert counts["ebs_volumes"]["count"] == 3  # 2 root volumes + 1
    assert counts["rds_instances"] == 1
    assert counts["ecs_clusters"] == 1
    assert counts["lambda_functions"] == 0
    assert counts["load_balancers"] == {"application": 1}
    assert result["s3_buckets_global"] == 1


async def test_empty_account(mocked_aws, call_tool):
    result = await call_tool("get_resource_inventory", region=REGION)

    counts = result["by_region"][REGION]
    assert counts["ec2_instances"] == {}
    assert counts["ebs_volumes"]["count"] == 0
    assert counts["nat_gateways"] == {}
    assert result["s3_buckets_global"] == 0


async def test_all_regions_lists_empty_regions_by_name(mocked_aws, call_tool):
    aws.client("ecs", "us-east-1").create_cluster(clusterName="demo")

    result = await call_tool("get_resource_inventory", region="all")

    assert list(result["by_region"]) == ["us-east-1"]
    assert REGION in result["empty_regions"]


async def test_access_denied(mocked_aws, deny, call_tool):
    deny("rds")

    result = await call_tool("get_resource_inventory", region=REGION)

    assert result["region_errors"][0]["error"] == "AccessDenied"
    assert result["s3_buckets_global"] == 0  # other services still answer
