from datetime import date

import pytest
import requests

from cloudops_mcp.tools import cost

pytestmark = pytest.mark.anyio

MOTO_CE_RESULTS = "http://motoapi.amazonaws.com/moto-api/static/ce/cost-and-usage-results"


def _group(service, amount):
    return {"Keys": [service], "Metrics": {"UnblendedCost": {"Amount": str(amount), "Unit": "USD"}}}


def _queue(*results):
    requests.post(MOTO_CE_RESULTS, json={"results": list(results)}, timeout=5)


async def test_cost_by_service(mocked_aws, call_tool):
    _queue({
        "ResultsByTime": [
            {"TimePeriod": {"Start": "2026-12-01", "End": "2026-12-24"}, "Estimated": True,
             "Total": {}, "Groups": [_group("Amazon Virtual Private Cloud", 3.6),
                                     _group("Amazon Elastic Compute Cloud - Compute", 1.25),
                                     _group("Tax", 0.0)]},
        ]
    })

    result = await call_tool("get_cost_summary")

    assert result["total"] == 4.85
    assert result["by_service"][0] == {"service": "Amazon Virtual Private Cloud", "cost": 3.6}
    assert len(result["by_service"]) == 2  # zero-cost services are left out
    assert result["estimated"] is True
    assert result["cost_explorer_requests"] == 1
    assert "0.01" in result["note"]


async def test_last_days_sums_months_and_caps_services(mocked_aws, call_tool):
    _queue({
        "ResultsByTime": [
            {"TimePeriod": {"Start": "2026-11-24", "End": "2026-12-01"}, "Total": {},
             "Groups": [_group("A", 1), _group("B", 2), _group("C", 3)]},
            {"TimePeriod": {"Start": "2026-12-01", "End": "2026-12-24"}, "Total": {},
             "Groups": [_group("A", 10)]},
        ]
    })

    result = await call_tool("get_cost_summary", period="last_days", days=30, top_n=1)

    assert result["by_service"] == [{"service": "A", "cost": 11.0}]
    assert result["other_services"] == {"count": 2, "cost": 5.0}
    assert result["total"] == 16.0


async def test_no_costs(mocked_aws, call_tool):
    result = await call_tool("get_cost_summary")

    assert result["total"] == 0
    assert result["summary"] == "No costs recorded for this period."


async def test_data_unavailable(mocked_aws, deny, call_tool):
    deny("ce", code="DataUnavailableException", message="Data is not available.")

    result = await call_tool("get_cost_summary")

    assert result["error"] == "DataUnavailableException"
    assert "no data" in result["message"]


async def test_cost_explorer_not_enabled(mocked_aws, deny, call_tool):
    deny("ce", code="AccessDeniedException", message="User not enabled for cost explorer access")

    result = await call_tool("get_cost_summary")

    assert "not enabled" in result["message"]


async def test_access_denied(mocked_aws, deny, call_tool):
    deny("ce")

    result = await call_tool("get_cost_summary")

    assert result["error"] == "AccessDenied"
    assert "hint" in result


def test_time_period():
    today = date(2026, 12, 23)
    assert cost._time_period("month_to_date", 30, today) == (date(2026, 12, 1), date(2026, 12, 24))
    assert cost._time_period("last_days", 7, today) == (date(2026, 12, 17), date(2026, 12, 24))
    # on the 1st of a month the period is still valid (start < exclusive end)
    start, end = cost._time_period("month_to_date", 30, date(2026, 12, 1))
    assert start < end
