"""AWS access for the server: one boto3 session, region handling, pagination and output helpers.

All AWS calls go through the profile named in AWS_PROFILE (default: cloudops-mcp), which is
expected to assume the read-only role from infra/. Nothing in this module writes to AWS.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
from collections.abc import Callable
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    ProfileNotFound,
    ReadTimeoutError,
)

logger = logging.getLogger("cloudops_mcp")

DEFAULT_PROFILE = "cloudops-mcp"
DEFAULT_REGION = "eu-west-3"
MAX_OUTPUT_CHARS = int(os.environ.get("CLOUDOPS_MAX_OUTPUT_CHARS", "20000"))
MAX_ITEMS = int(os.environ.get("CLOUDOPS_MAX_ITEMS", "50"))

_REGION_RE = re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$")
_BOTO_CONFIG = Config(
    retries={"max_attempts": 5, "mode": "standard"},
    connect_timeout=5,
    read_timeout=20,
    user_agent_extra="cloudops-mcp",
)


class ToolInputError(ValueError):
    """Raised for invalid tool arguments; returned to the client as a readable message."""


def profile_name() -> str:
    return os.environ.get("AWS_PROFILE") or DEFAULT_PROFILE


def default_region() -> str:
    return os.environ.get("CLOUDOPS_DEFAULT_REGION") or DEFAULT_REGION


@functools.cache
def get_session() -> boto3.Session:
    """One session per process, so the assumed-role credentials are cached and refreshed by botocore."""
    return boto3.Session(profile_name=profile_name())


def client(service: str, region: str | None = None) -> Any:
    return get_session().client(service, region_name=region or default_region(), config=_BOTO_CONFIG)


def paginate(api: Any, operation: str, result_key: str, **kwargs: Any) -> list[dict[str, Any]]:
    """Fetch all pages of a paginated API call and return one flat list."""
    items: list[dict[str, Any]] = []
    for page in api.get_paginator(operation).paginate(**kwargs):
        items.extend(page.get(result_key, []))
    return items


def resolve_regions(region: str) -> list[str]:
    """Return [region] for one region, or every region enabled in the account for 'all'."""
    region = (region or "").strip().lower()
    if region == "all":
        regions = client("ec2").describe_regions()["Regions"]  # enabled regions only
        return sorted(r["RegionName"] for r in regions)
    if not _REGION_RE.match(region):
        raise ToolInputError(f"'{region}' is not a valid AWS region name. Use e.g. 'eu-west-3' or 'all'.")
    return [region]


def tag_value(resource: dict[str, Any], key: str) -> str | None:
    for tag in resource.get("Tags") or []:
        if tag.get("Key") == key:
            return tag.get("Value")
    return None


def tags_dict(resource: dict[str, Any]) -> dict[str, str]:
    return {t["Key"]: t["Value"] for t in resource.get("Tags") or []}


def cap_list(items: list[Any], limit: int | None = None) -> dict[str, Any]:
    """Keep at most `limit` items and say how many were left out."""
    limit = MAX_ITEMS if limit is None else limit
    result: dict[str, Any] = {"count": len(items), "items": items[:limit]}
    if len(items) > limit:
        result["omitted"] = len(items) - limit
    return result


def _shorten_lists(data: Any, limit: int) -> Any:
    """Return a copy of `data` where every list keeps at most `limit` items plus a marker."""
    if isinstance(data, dict):
        return {k: _shorten_lists(v, limit) for k, v in data.items()}
    if isinstance(data, list):
        items = [_shorten_lists(v, limit) for v in data[:limit]]
        if len(data) > limit:
            items.append(f"... {len(data) - limit} more not shown (output size limit)")
        return items
    return data


def _dumps(data: Any) -> str:
    return json.dumps(data, default=str, separators=(",", ":"), ensure_ascii=False)


def to_text(data: Any) -> str:
    """Compact JSON, capped at MAX_OUTPUT_CHARS so a large account cannot flood the client.

    If the JSON is too long, lists are shortened step by step, so the result always stays valid JSON.
    """
    text = _dumps(data)
    for limit in (20, 10, 5, 1):
        if len(text) <= MAX_OUTPUT_CHARS:
            return text
        text = _dumps(_shorten_lists(data, limit))
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return _dumps({"error": "OutputTooLarge", "message": "Result too large even after shortening lists. "
                   "Scan one region instead of 'all'.", "partial": text[: MAX_OUTPUT_CHARS // 2]})


def describe_error(exc: Exception) -> dict[str, str]:
    """Turn an AWS/botocore exception into a short message the model can act on."""
    if isinstance(exc, ClientError):
        err = exc.response.get("Error", {})
        code = err.get("Code", "ClientError")
        message = err.get("Message", str(exc))
        result = {"error": code, "message": message}
        if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "AuthFailure"}:
            result["hint"] = (
                "The read-only role does not allow this call. Check the IAM policy in infra/ "
                "and that AWS_PROFILE points to the cloudops-mcp profile."
            )
        return result
    if isinstance(exc, ProfileNotFound):
        return {
            "error": "ProfileNotFound",
            "message": str(exc),
            "hint": "Add the cloudops-mcp profile to ~/.aws/config or set AWS_PROFILE.",
        }
    if isinstance(exc, NoCredentialsError):
        return {"error": "NoCredentials", "message": str(exc)}
    if isinstance(exc, ToolInputError):
        return {"error": "InvalidInput", "message": str(exc)}
    if isinstance(exc, BotoCoreError):
        return {"error": type(exc).__name__, "message": str(exc)}
    return {"error": type(exc).__name__, "message": str(exc)}


def run(func: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    """Run a tool body, return compact JSON text, and turn any exception into a readable error message."""
    try:
        return to_text(func(*args, **kwargs))
    except Exception as exc:  # the client must get a message, never a crashed server
        logger.warning("%s failed: %s", getattr(func, "__name__", "tool"), exc)
        return to_text(describe_error(exc))


def per_region(regions: list[str], scan: Callable[[str], dict[str, Any]]) -> tuple[dict[str, Any], list]:
    """Run `scan` for each region; one failing region is reported and skipped, not fatal."""
    results: dict[str, Any] = {}
    errors: list[dict[str, str]] = []
    for region in regions:
        try:
            results[region] = scan(region)
        except (ClientError, EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as exc:
            errors.append({"region": region, **describe_error(exc)})
    return results, errors
