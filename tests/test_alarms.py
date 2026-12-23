import pytest

from cloudops_mcp import aws

from .conftest import REGION

pytestmark = pytest.mark.anyio


def _alarm(cw, name, threshold=80.0):
    cw.put_metric_alarm(
        AlarmName=name, Namespace="AWS/EC2", MetricName="CPUUtilization", Statistic="Average",
        Dimensions=[{"Name": "InstanceId", "Value": "i-123"}], Period=300, EvaluationPeriods=1,
        Threshold=threshold, ComparisonOperator="GreaterThanThreshold",
    )


async def test_lists_alarms_in_alarm_state(mocked_aws, call_tool):
    cw = aws.client("cloudwatch", REGION)
    _alarm(cw, "cpu-high")
    _alarm(cw, "cpu-ok")
    cw.set_alarm_state(AlarmName="cpu-high", StateValue="ALARM", StateReason="Threshold crossed: 1 datapoint")

    result = await call_tool("list_active_alarms", region=REGION)

    assert result["alarms_in_alarm_state"] == 1
    alarm = result["by_region"][REGION]["items"][0]
    assert alarm["name"] == "cpu-high"
    assert alarm["metric"] == "AWS/EC2/CPUUtilization [InstanceId=i-123]"
    assert alarm["condition"] == "GreaterThanThreshold 80.0"
    assert alarm["statistic"] == "Average"
    assert alarm["in_alarm_since"]
    assert alarm["reason"].startswith("Threshold crossed")


async def test_no_alarms(mocked_aws, call_tool):
    _alarm(aws.client("cloudwatch", REGION), "cpu-ok")

    result = await call_tool("list_active_alarms", region=REGION)

    assert result["alarms_in_alarm_state"] == 0
    assert result["summary"] == "No CloudWatch alarms are in the ALARM state."


async def test_access_denied(mocked_aws, deny, call_tool):
    deny("cloudwatch")

    result = await call_tool("list_active_alarms", region=REGION)

    assert result["region_errors"][0]["error"] == "AccessDenied"
