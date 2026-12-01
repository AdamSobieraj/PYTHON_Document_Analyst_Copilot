"""Unit tests: MCP gateway reconnect + honest degraded status.

A session that dies between health checks must be re-established on the
next call (one reconnect + one retry), and the gateway must report which
servers are degraded instead of pretending everything is connected.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

import iso_insight.adapters.tools.mcp as mcp_mod
from iso_insight.adapters.tools.mcp import MCPToolGateway
from iso_insight.config import Settings
from iso_insight.exceptions import ToolCallError, TransientToolCallError


def _payload() -> SimpleNamespace:
    return SimpleNamespace(
        structured_content={"results": [{"quote": "walidacja ISO 20022", "id": "1"}]},
        isError=False,
    )


class _StubSession:
    """ClientSession stand-in: prepared outcomes in order (exceptions are raised)."""

    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    async def call_tool(self, tool: str, arguments: dict[str, Any]) -> Any:
        self.calls += 1
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _FakeStart:
    """Records reconnect attempts; installs the given session on success."""

    def __init__(self, gateway: MCPToolGateway, session: Any, *, success: bool = True) -> None:
        self._gateway = gateway
        self._session = session
        self._success = success
        self.attempts: list[str] = []

    async def __call__(self, server_name: str, cfg: Any) -> bool:
        self.attempts.append(server_name)
        if self._success:
            self._gateway._sessions[server_name] = self._session
        return self._success


@pytest.fixture
def gateway(settings: Settings) -> MCPToolGateway:
    return MCPToolGateway(settings)


async def test_call_without_session_reconnects_once(
    gateway: MCPToolGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = _StubSession([_payload()])
    fake = _FakeStart(gateway, good)
    monkeypatch.setattr(gateway, "_try_start", fake)
    result = await gateway.call("rag_default", "rag_search", {"query": "x"})
    assert result == {"results": [{"quote": "walidacja ISO 20022", "id": "1"}]}
    assert fake.attempts == ["rag_default"]
    assert good.calls == 1
    assert gateway.status().degraded == {}


async def test_dead_session_reconnects_and_retries(
    gateway: MCPToolGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead = _StubSession([RuntimeError("connection closed")])
    good = _StubSession([_payload()])
    gateway._sessions["rag_default"] = dead
    fake = _FakeStart(gateway, good)
    monkeypatch.setattr(gateway, "_try_start", fake)
    result = await gateway.call("rag_default", "rag_search", {"query": "x"})
    assert result == {"results": [{"quote": "walidacja ISO 20022", "id": "1"}]}
    assert dead.calls == 1
    assert good.calls == 1
    assert fake.attempts == ["rag_default"]  # exactly one reconnect
    assert gateway.status().degraded == {}


async def test_retry_waits_with_backoff_before_second_attempt(
    gateway: MCPToolGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    # CLAUDE.md: transient failures retry with backoff + jitter — an
    # immediate second attempt lands in the same outage window.
    dead = _StubSession([RuntimeError("connection closed")])
    good = _StubSession([_payload()])
    gateway._sessions["rag_default"] = dead
    monkeypatch.setattr(gateway, "_try_start", _FakeStart(gateway, good))
    delays: list[int] = []

    def _record_backoff(attempt: int, *, base_delay: float = 0.5, max_delay: float = 30.0) -> float:
        delays.append(attempt)
        return 0.0  # no real waiting in the test

    monkeypatch.setattr(mcp_mod, "backoff_delay", _record_backoff)
    result = await gateway.call("rag_default", "rag_search", {"query": "x"})
    assert result is not None
    assert good.calls == 1
    assert delays == [0]  # exactly one jittered backoff before the single retry


async def test_persistent_failure_raises_after_one_retry(
    gateway: MCPToolGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead = _StubSession([RuntimeError("boom")])
    also_dead = _StubSession([RuntimeError("still boom")])
    gateway._sessions["rag_default"] = dead
    fake = _FakeStart(gateway, also_dead)
    monkeypatch.setattr(gateway, "_try_start", fake)
    with pytest.raises(TransientToolCallError):
        await gateway.call("rag_default", "rag_search", {"query": "x"})
    assert fake.attempts == ["rag_default"]
    assert also_dead.calls == 1
    assert gateway.status().degraded["rag_default"]


async def test_timeout_triggers_reconnect(
    gateway: MCPToolGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _hang(tool: str, arguments: dict[str, Any]) -> Any:
        await asyncio.sleep(5)
        return _payload()

    hanging = _StubSession([])
    hanging.call_tool = _hang  # type: ignore[method-assign]
    good = _StubSession([_payload()])
    gateway._sessions["rag_default"] = hanging
    fake = _FakeStart(gateway, good)
    monkeypatch.setattr(gateway, "_try_start", fake)
    result = await gateway.call("rag_default", "rag_search", {"query": "x"}, timeout=0.05)
    assert good.calls == 1
    assert fake.attempts == ["rag_default"]
    assert gateway.status().degraded == {}
    assert result is not None


async def test_reconnect_failure_raises_tool_call_error(
    gateway: MCPToolGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeStart(gateway, _StubSession([_payload()]), success=False)
    monkeypatch.setattr(gateway, "_try_start", fake)
    with pytest.raises(ToolCallError):
        await gateway.call("rag_default", "rag_search", {"query": "x"})
    assert fake.attempts == ["rag_default"]
    assert gateway.status().degraded["rag_default"]


async def test_unknown_server_raises_without_reconnect(
    gateway: MCPToolGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeStart(gateway, _StubSession([_payload()]))
    monkeypatch.setattr(gateway, "_try_start", fake)
    with pytest.raises(ToolCallError):
        await gateway.call("ghost_server", "search", {"query": "x"})
    assert fake.attempts == []


async def test_success_clears_degraded_state(gateway: MCPToolGateway) -> None:
    ok = _StubSession([_payload()])
    gateway._sessions["rag_default"] = ok
    gateway._last_errors["rag_default"] = "stary błąd"
    assert gateway.status().degraded == {"rag_default": "stary błąd"}
    await gateway.call("rag_default", "rag_search", {"query": "x"})
    assert gateway.status().degraded == {}
