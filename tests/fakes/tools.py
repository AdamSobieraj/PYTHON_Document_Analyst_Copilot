"""In-memory ToolGateway fake: canned payloads per server.

Each server maps to a payload returned by ``call`` (any shape the
retrieval normalisation understands) or to an ``Exception`` instance
that is raised instead. Unknown servers raise :class:`ToolCallError`,
the same way the real gateway does when a session is missing.
"""

from __future__ import annotations

from typing import Any

from iso_insight.exceptions import ToolCallError
from iso_insight.ports.tools import ToolGateway
from iso_insight.schemas.mcp import ToolStatus


class FakeToolGateway(ToolGateway):
    def __init__(self, sessions: dict[str, Any] | None = None) -> None:
        self.sessions: dict[str, Any] = dict(sessions or {})
        self.startup_errors: list[str] = []
        self.degraded: dict[str, str] = {}
        self.calls: list[dict[str, Any]] = []
        self.started = False
        self.stopped = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def call(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append(
            {"server": server, "tool": tool, "arguments": dict(arguments), "timeout": timeout}
        )
        if server not in self.sessions:
            raise ToolCallError(f"brak sesji dla serwera: {server}")
        payload = self.sessions[server]
        if isinstance(payload, Exception):
            raise payload
        return payload

    def status(self) -> ToolStatus:
        return ToolStatus(
            connected=sorted(self.sessions),
            startup_errors=list(self.startup_errors),
            degraded=dict(self.degraded),
        )
