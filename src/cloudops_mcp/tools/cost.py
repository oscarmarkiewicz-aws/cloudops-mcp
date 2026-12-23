"""Cost summary by service from Cost Explorer (GetCostAndUsage, endpoint in us-east-1)."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from botocore.exceptions import ClientError

from cloudops_mcp.aws import ToolInputError, client

CE_REGION = "us-east-1"  # Cost Explorer has a single endpoint: ce.us-east-1.amazonaws.com
METRIC = "UnblendedCost"
MAX_PAGES = 5  # every request is billed, so pagination is bounded


def _time_period(period: str, days: int, today: date) -> tuple[date, date]:
    """Return (start, end) with an exclusive end, as GetCostAndUsage expects."""
    end = today + timedelta(days=1)  # include today's (partial) data
    if period == "month_to_date":
        return today.replace(day=1), end
    if period == "last_days":
        if not 1 <= days <= 365:
            raise ToolInputError("days must be between 1 and 365.")
        return end - timedelta(days=days), end
    raise ToolInputError("period must be 'month_to_date' or 'last_days'.")


def get_cost_summary(period: str, days: int, top_n: int, today: date | None = None) -> dict[str, Any]:
    start, end = _time_period(period, days, today or datetime.now(UTC).date())
    ce = client("ce", CE_REGION)

    totals: dict[str, float] = defaultdict(float)
    unit = "USD"
    estimated = False
    requests = 0
    kwargs: dict[str, Any] = {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": "MONTHLY",
        "Metrics": [METRIC],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
    }
    try:
        while True:
            response = ce.get_cost_and_usage(**kwargs)
            requests += 1
            for result in response.get("ResultsByTime", []):
                estimated = estimated or result.get("Estimated", False)
                for group in result.get("Groups", []):
                    amount = group["Metrics"][METRIC]
                    totals[group["Keys"][0]] += float(amount["Amount"])
                    unit = amount.get("Unit", unit)
            token = response.get("NextPageToken")
            if not token or requests >= MAX_PAGES:
                break
            kwargs["NextPageToken"] = token
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        message = exc.response.get("Error", {}).get("Message", "")
        if code == "DataUnavailableException":
            return {"error": code, "message": "Cost Explorer has no data for this period yet. "
                    "Data appears about 24 hours after Cost Explorer is enabled."}
        if "not enabled" in message.lower():
            return {"error": code, "message": "Cost Explorer is not enabled for this account. "
                    "Enable it once in the Billing and Cost Management console.", "detail": message}
        raise

    total = sum(totals.values())
    services = sorted(((s, c) for s, c in totals.items() if round(c, 2) != 0), key=lambda kv: kv[1], reverse=True)
    top = [{"service": s, "cost": round(c, 2)} for s, c in services[:top_n]]
    report: dict[str, Any] = {
        "period": {"start": start.isoformat(), "end_exclusive": end.isoformat(), "type": period},
        "metric": METRIC,
        "unit": unit,
        "total": round(total, 2),
        "estimated": estimated,
        "by_service": top,
        "cost_explorer_requests": requests,
        "note": f"Each Cost Explorer API request is billed (USD 0.01). This call made {requests}.",
    }
    rest = services[top_n:]
    if rest:
        report["other_services"] = {"count": len(rest), "cost": round(sum(c for _, c in rest), 2)}
    if not top:
        report["summary"] = "No costs recorded for this period."
    return report
