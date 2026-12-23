"""CloudWatch alarms that are currently in the ALARM state."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cloudops_mcp.aws import cap_list, client, per_region, resolve_regions

MAX_REASON_CHARS = 200


def _metric(alarm: dict[str, Any]) -> str:
    if alarm.get("MetricName"):
        dims = ",".join(f"{d['Name']}={d['Value']}" for d in alarm.get("Dimensions", []))
        return f"{alarm.get('Namespace')}/{alarm['MetricName']}" + (f" [{dims}]" if dims else "")
    if alarm.get("Metrics"):  # metric math or anomaly detection alarm
        return "metric math: " + ", ".join(m.get("Expression") or m.get("Id", "") for m in alarm["Metrics"])
    return "unknown"


def _metric_alarm(alarm: dict[str, Any]) -> dict[str, Any]:
    since = alarm.get("StateUpdatedTimestamp")
    return {
        "name": alarm["AlarmName"],
        "metric": _metric(alarm),
        "statistic": alarm.get("Statistic") or alarm.get("ExtendedStatistic"),
        "condition": f"{alarm.get('ComparisonOperator')} {alarm.get('Threshold')}",
        "period_s": alarm.get("Period"),
        "evaluation_periods": alarm.get("EvaluationPeriods"),
        "in_alarm_since": since,
        "in_alarm_for_minutes": int((datetime.now(UTC) - since).total_seconds() // 60) if since else None,
        "reason": (alarm.get("StateReason") or "")[:MAX_REASON_CHARS],
        "actions_enabled": alarm.get("ActionsEnabled"),
    }


def _composite_alarm(alarm: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": alarm["AlarmName"],
        "type": "composite",
        "rule": (alarm.get("AlarmRule") or "")[:MAX_REASON_CHARS],
        "in_alarm_since": alarm.get("StateUpdatedTimestamp"),
        "reason": (alarm.get("StateReason") or "")[:MAX_REASON_CHARS],
    }


def scan_region(region: str) -> dict[str, Any]:
    cw = client("cloudwatch", region)
    metric_alarms: list[dict] = []
    composite_alarms: list[dict] = []
    pages = cw.get_paginator("describe_alarms").paginate(
        StateValue="ALARM", AlarmTypes=["MetricAlarm", "CompositeAlarm"]
    )
    for page in pages:
        metric_alarms += page.get("MetricAlarms", [])
        composite_alarms += page.get("CompositeAlarms", [])
    alarms = [_metric_alarm(a) for a in metric_alarms] + [_composite_alarm(a) for a in composite_alarms]
    alarms.sort(key=lambda a: str(a.get("in_alarm_since") or ""))
    return cap_list(alarms)


def list_active_alarms(region: str) -> dict[str, Any]:
    regions = resolve_regions(region)
    results, errors = per_region(regions, scan_region)
    active = {r: a for r, a in results.items() if a["count"]}
    report: dict[str, Any] = {
        "regions_scanned": len(regions),
        "alarms_in_alarm_state": sum(a["count"] for a in active.values()),
        "by_region": active,
    }
    if not active:
        report["summary"] = "No CloudWatch alarms are in the ALARM state."
    if errors:
        report["region_errors"] = errors
    return report
