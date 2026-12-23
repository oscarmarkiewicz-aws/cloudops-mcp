"""cloudops-mcp: a read-only MCP server for inspecting one AWS account over stdio.

Every tool only calls Describe/List/Get APIs through the read-only role from infra/.
stdout is the MCP wire, so all logging goes to stderr.
"""

from __future__ import annotations

import logging
import sys
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from cloudops_mcp import aws
from cloudops_mcp.tools import alarms, cost, idle, inventory, security

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                            open_world_hint=True)

Region = Annotated[
    str,
    Field(description="AWS region name such as 'eu-west-3', or 'all' for every region enabled in the account."),
]

mcp = MCPServer(
    "cloudops-mcp",
    version="1.0.0",
    instructions=(
        "Read-only tools for one AWS account. Nothing can be created, changed or deleted. "
        "Results are compact JSON. Lists are capped; 'omitted' says how many items were left out. "
        "If a result has an 'error' key, explain it to the user instead of retrying in a loop. "
        "get_cost_summary calls the paid Cost Explorer API (USD 0.01 per request): call it only when "
        "the user asks about costs."
    ),
)


@mcp.tool(title="Find idle resources", annotations=READ_ONLY, structured_output=False)
def find_idle_resources(
    region: Region = aws.DEFAULT_REGION,
    snapshot_age_days: Annotated[int, Field(ge=0, le=3650, description="Report snapshots at least this old.")] = 30,
) -> str:
    """Find forgotten resources that cost money for nothing.

    Checks: unattached EBS volumes, EBS snapshots older than snapshot_age_days, stopped EC2 instances,
    unassociated Elastic IPs, active NAT Gateways, CloudWatch log groups without retention, and untagged
    resources. Every finding has a short 'why' that explains how it is billed. Only non-empty checks are
    returned. Use region='all' to scan every enabled region (slower).
    """
    return aws.run(idle.find_idle_resources, region, snapshot_age_days)


@mcp.tool(title="Cost summary by service", annotations=READ_ONLY, structured_output=False)
def get_cost_summary(
    period: Annotated[
        Literal["month_to_date", "last_days"],
        Field(description="'month_to_date' (from the 1st of this month) or 'last_days' (the last N days)."),
    ] = "month_to_date",
    days: Annotated[int, Field(ge=1, le=365, description="Number of days for period='last_days'.")] = 30,
    top_n: Annotated[int, Field(ge=1, le=50, description="How many services to list by name.")] = 15,
) -> str:
    """Unblended cost per AWS service from Cost Explorer, highest first, with the total.

    Note: Cost Explorer API requests are billed by AWS at USD 0.01 each, so call this only when the user
    asks about costs, and not repeatedly. The current day is included and may be incomplete; recent data
    is marked as estimated. If Cost Explorer is not enabled or has no data yet, a clear message is returned.
    """
    return aws.run(cost.get_cost_summary, period, days, top_n)


@mcp.tool(title="Active CloudWatch alarms", annotations=READ_ONLY, structured_output=False)
def list_active_alarms(region: Region = aws.DEFAULT_REGION) -> str:
    """List CloudWatch alarms that are currently in the ALARM state.

    For each alarm: name, metric (namespace/name and dimensions), statistic, condition (operator and
    threshold), since when it has been in ALARM, and the state reason. Composite alarms are included.
    """
    return aws.run(alarms.list_active_alarms, region)


@mcp.tool(title="Resource inventory", annotations=READ_ONLY, structured_output=False)
def get_resource_inventory(region: Region = aws.DEFAULT_REGION) -> str:
    """Count resources: EC2 instances by state, EBS volumes (count, total GiB, unattached), RDS instances,
    Lambda functions, ECS clusters, load balancers by type, active NAT Gateways, and S3 buckets (global).

    With region='all', regions without any of these resources are listed by name only.
    """
    return aws.run(inventory.get_resource_inventory, region)


@mcp.tool(title="Basic security checks", annotations=READ_ONLY, structured_output=False)
def check_security_basics(region: Region = aws.DEFAULT_REGION) -> str:
    """Run basic account security checks.

    Root account MFA and root access keys, IAM users without MFA, active access keys older than 90 days,
    S3 Block Public Access (account level and per bucket), and security groups in the given region that
    allow inbound traffic from 0.0.0.0/0 or ::/0 on anything other than TCP 80 and 443. Access key IDs
    are shortened to their last 4 characters.
    """
    return aws.run(security.check_security_basics, region)


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("botocore").setLevel(logging.WARNING)
    mcp.run()  # stdio transport is the default


if __name__ == "__main__":
    main()
