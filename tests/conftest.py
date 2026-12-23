"""Shared fixtures: a fake cloudops-mcp profile, moto for every AWS call, and an in-memory MCP client."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from botocore.exceptions import ClientError
from mcp import Client
from moto import mock_aws

from cloudops_mcp import aws
from cloudops_mcp.server import mcp

REGION = "eu-west-3"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def fake_profile(tmp_path, monkeypatch):
    """A throwaway AWS config with a static 'cloudops-mcp' profile, so tests never touch real credentials."""
    config = tmp_path / "config"
    config.write_text(
        "[profile cloudops-mcp]\n"
        "aws_access_key_id = testing\n"
        "aws_secret_access_key = testing\n"
        f"region = {REGION}\n"
    )
    monkeypatch.setenv("AWS_CONFIG_FILE", str(config))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    monkeypatch.setenv("AWS_PROFILE", "cloudops-mcp")
    monkeypatch.setenv("MOTO_EC2_LOAD_DEFAULT_AMIS", "false")  # no default AMIs and their snapshots
    for var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(var, raising=False)
    aws.get_session.cache_clear()
    yield
    aws.get_session.cache_clear()


@pytest.fixture
def mocked_aws():
    with mock_aws():
        yield


@pytest.fixture
def ec2(mocked_aws):
    return aws.client("ec2", REGION)


@pytest.fixture
def deny(monkeypatch) -> Callable[..., None]:
    """Make every call to the given service fail with an AWS error (AccessDenied by default)."""

    def _deny(service: str, code: str = "AccessDenied", message: str = "not authorized") -> None:
        original = aws.client

        def client(name: str, region: str | None = None) -> Any:
            api = original(name, region)
            if name == service:
                def raise_denied(**kwargs: Any) -> None:
                    raise ClientError(
                        {"Error": {"Code": code, "Message": message}}, kwargs["model"].name
                    )

                api.meta.events.register("before-call.*.*", raise_denied)
            return api

        monkeypatch.setattr(aws, "client", client)
        for module in ("idle", "cost", "alarms", "inventory", "security"):
            monkeypatch.setattr(f"cloudops_mcp.tools.{module}.client", client, raising=False)

    return _deny


@pytest.fixture
def call_tool() -> Callable[..., Any]:
    """Call a tool through a real MCP client session (in memory) and return the parsed JSON result."""

    async def _call(name: str, **arguments: Any) -> dict[str, Any]:
        async with Client(mcp, raise_exceptions=True) as client:
            result = await client.call_tool(name, arguments)
        assert not result.is_error, result.content
        return json.loads(result.content[0].text)

    return _call
