"""Unit: the tool gateway counts failed calls per server (mcp_call_failures).

A failed ``call`` must increment the per-server counter exactly once and
still raise the domain exception — metrics are best-effort and never
swallow the error.
"""

from __future__ import annotations

import pytest

from iso_insight.adapters.tools.mcp import MCPToolGateway
from iso_insight.config import Settings
from iso_insight.exceptions import ToolCallError
from tests.fakes.metrics import FakeMetrics


async def test_failed_call_is_counted_once_for_the_server() -> None:
    metrics = FakeMetrics()
    gateway = MCPToolGateway(Settings(_env_file=None), metrics)
    # An unknown server has no session and no reconnect target: a clean,
    # deterministic failure without any network.
    with pytest.raises(ToolCallError):
        await gateway.call("no_such_server", "tool", {})
    assert metrics.mcp_call_failures["no_such_server"] == 1


async def test_repeated_failures_accumulate() -> None:
    metrics = FakeMetrics()
    gateway = MCPToolGateway(Settings(_env_file=None), metrics)
    for _ in range(3):
        with pytest.raises(ToolCallError):
            await gateway.call("no_such_server", "tool", {})
    assert metrics.mcp_call_failures["no_such_server"] == 3


async def test_gateway_without_metrics_still_raises() -> None:
    gateway = MCPToolGateway(Settings(_env_file=None))
    with pytest.raises(ToolCallError):
        await gateway.call("no_such_server", "tool", {})
