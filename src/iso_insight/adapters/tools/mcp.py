"""MCP tool gateway: one long-lived client session per configured server.

Implements the :class:`~iso_insight.ports.tools.ToolGateway` port over
the ``mcp`` SDK. Startup is best-effort per server: a failing server is
recorded in ``ToolStatus.startup_errors`` and the workflow degrades to
the sources that did load. A session that dies later is re-established
on the next call (one reconnect + one retry), and servers whose last
tool call failed are reported in ``ToolStatus.degraded`` instead of
pretending to be healthy. Tool-call failures are mapped onto the
domain exceptions (``TransientToolCallError`` for timeouts and
transport errors, ``ToolCallError`` for permanent ones).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from typing import Any

from iso_insight.config import Settings
from iso_insight.exceptions import ToolCallError, TransientToolCallError
from iso_insight.pipeline.retry import backoff_delay
from iso_insight.ports.metrics import Metrics
from iso_insight.ports.tools import ToolGateway
from iso_insight.schemas.mcp import MCPServerConfig, ToolStatus

logger = logging.getLogger("iso_insight.tools")

try:  # the SDK is optional at import time — the gateway degrades gracefully without it
    from mcp import ClientSession
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamable_http_client
except Exception:  # pragma: no cover - exercised only when mcp is absent
    ClientSession = None  # type: ignore[assignment,misc]
    sse_client = None  # type: ignore[assignment]
    streamable_http_client = None  # type: ignore[assignment]

try:  # mcp 2.x wants an owned httpx2 client; 1.x takes headers/timeout directly
    import httpx2
except Exception:  # pragma: no cover - version-dependent
    httpx2 = None  # type: ignore[assignment]


def _streamable_http_params() -> set[str]:
    """Parameter names of the installed streamable_http_client (mcp version detection)."""
    if streamable_http_client is None:
        return set()
    try:
        return set(inspect.signature(streamable_http_client).parameters)
    except (TypeError, ValueError):
        return set()


def _result_field(result: Any, *names: str) -> Any:
    """First non-None attribute among ``names`` (SDK field spelling varies by version)."""
    for name in names:
        value = getattr(result, name, None)
        if value is not None:
            return value
    return None


def _block_text(block: Any) -> str:
    """The text of one content block.

    The mcp SDK returns blocks as pydantic models (``TextContent`` with a
    ``.text`` attribute), never as dicts — plain dicts are tolerated on top.
    """
    text = getattr(block, "text", None)
    if text is None and isinstance(block, dict):
        text = block.get("text")
    return str(text) if text is not None else ""


def _parse_mcp_result(result: Any) -> Any:
    """Extract the tool payload: structured content first, else concatenated text blocks."""
    structured = _result_field(result, "structured_content", "structuredContent")
    if structured is not None:
        return structured
    blocks = _result_field(result, "content") or []
    parts = [_block_text(block) for block in blocks]
    combined = "\n".join(part for part in parts if part).strip()
    if not combined:
        return {}
    try:
        return json.loads(combined)
    except json.JSONDecodeError:
        return {"text": combined}


class MCPToolGateway(ToolGateway):
    """One MCP session per configured server; start/stop are idempotent."""

    def __init__(self, settings: Settings, metrics: Metrics | None = None) -> None:
        self._settings = settings
        self._metrics = metrics
        self._sessions: dict[str, Any] = {}
        self._contexts: list[tuple[str, Any, Any]] = []
        self._owned_clients: dict[str, Any] = {}
        self._startup_errors: list[str] = []
        self._last_errors: dict[str, str] = {}

    async def start(self) -> None:
        """Open a session to every configured server; failures are collected, not raised."""
        self._startup_errors = []
        if self._contexts:
            await self.stop()
        if ClientSession is None or streamable_http_client is None or sse_client is None:
            self._startup_errors.append("Biblioteka mcp nie jest dostępna — narzędzia wyłączone.")
            return
        for server_name, cfg in self._settings.mcp_servers.items():
            # One child task per server: the MCP SDK's internal anyio cancel scopes
            # cancel the task they run in. A dead server must die in its own task,
            # otherwise the leaked CancelledError poisons every later anyio
            # checkpoint in this process (the task's cancelling() stays > 0).
            task = asyncio.create_task(
                self._start_one(server_name, cfg), name=f"mcp-start-{server_name}"
            )
            try:
                await asyncio.wait_for(task, timeout=cfg.timeout)
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None and current.cancelling() > 0:
                    # Cancelled from outside (shutdown, test teardown) — propagate.
                    task.cancel()
                    raise
                self._startup_errors.append(f"{server_name}: przerwane podczas startu")
            except TimeoutError:
                self._startup_errors.append(f"{server_name}: timeout startu ({cfg.timeout:.0f}s)")
            except BaseException as exc:
                logger.exception("MCP server startup failed: %s", server_name)
                self._startup_errors.append(f"{server_name}: {exc.__class__.__name__}")

    async def _start_one(self, server_name: str, cfg: MCPServerConfig) -> None:
        if cfg.transport == "streamable_http":
            if "http_client" in _streamable_http_params() and httpx2 is not None:
                owned_client = httpx2.AsyncClient(
                    headers=cfg.headers, timeout=httpx2.Timeout(cfg.timeout)
                )
                self._owned_clients[server_name] = owned_client
                client_cm = streamable_http_client(cfg.url, http_client=owned_client)
            else:  # mcp 1.x signature
                client_cm = streamable_http_client(  # type: ignore[call-arg]
                    url=cfg.url, headers=cfg.headers, timeout=cfg.timeout
                )
        elif cfg.transport == "sse":
            client_cm = sse_client(url=cfg.url, headers=cfg.headers, timeout=cfg.timeout)
        else:
            raise ToolCallError(f"Nieobsługiwany transport: {cfg.transport}")
        session: Any = None
        session_entered = False
        try:
            entered = await client_cm.__aenter__()
            read, write = entered
            session = ClientSession(read, write)
            await session.__aenter__()
            session_entered = True
            await session.initialize()
        except BaseException:
            # initialize() can fail after the session was entered — close it then,
            # not just the client context.
            await self._teardown_one(server_name, client_cm, session if session_entered else None)
            self._owned_clients.pop(server_name, None)
            raise
        self._sessions[server_name] = session
        self._contexts.append((server_name, client_cm, session))

    async def _teardown_one(self, server_name: str, client_cm: Any, session: Any | None) -> None:
        if session is not None:
            try:
                await session.__aexit__(None, None, None)
            except Exception:
                logger.debug("MCP session close failed: %s", server_name, exc_info=True)
        try:
            await client_cm.__aexit__(None, None, None)
        except Exception:
            logger.debug("MCP client close failed: %s", server_name, exc_info=True)
        owned_client = self._owned_clients.pop(server_name, None)
        if owned_client is not None:
            try:
                await owned_client.aclose()
            except Exception:
                logger.debug("MCP http client close failed: %s", server_name, exc_info=True)

    async def stop(self) -> None:
        """Close every session (idempotent — safe to call twice)."""
        while self._contexts:
            server_name, client_cm, session = self._contexts.pop()
            await self._teardown_one(server_name, client_cm, session)
            self._sessions.pop(server_name, None)
        self._owned_clients.clear()

    async def _ensure_session(self, server: str, cfg: MCPServerConfig | None) -> Any:
        """The live session for ``server``, reconnecting once when it is missing."""
        session = self._sessions.get(server)
        if session is not None:
            return session
        if cfg is None:
            raise ToolCallError(f"Serwer MCP niedostępny: {server}")
        if not await self._try_start(server, cfg):
            self._mark_degraded(server, "sesja niedostępna, reconnect nieudany")
            raise ToolCallError(f"Serwer MCP niedostępny: {server}")
        return self._sessions[server]

    async def _recover(self, server: str, cfg: MCPServerConfig | None, error: str) -> Any:
        """A call failed: tear the dead session down, reconnect, return the new one."""
        self._mark_degraded(server, error)
        if cfg is None:
            raise ToolCallError(f"Serwer MCP niedostępny: {server}")
        await self._drop_one(server)
        if not await self._try_start(server, cfg):
            self._mark_degraded(server, f"reconnect nieudany po: {error}")
            raise ToolCallError(f"Serwer MCP niedostępny: {server}")
        return self._sessions[server]

    async def _drop_one(self, server_name: str) -> None:
        """Tear down one server's client context + session (if present)."""
        for i, (name, client_cm, session) in enumerate(self._contexts):
            if name == server_name:
                self._contexts.pop(i)
                await self._teardown_one(server_name, client_cm, session)
                break
        self._sessions.pop(server_name, None)

    async def _try_start(self, server_name: str, cfg: MCPServerConfig) -> bool:
        """One startup attempt in a child task (same cancel-scope isolation as start())."""
        if ClientSession is None or streamable_http_client is None or sse_client is None:
            return False
        task = asyncio.create_task(
            self._start_one(server_name, cfg), name=f"mcp-reconnect-{server_name}"
        )
        try:
            await asyncio.wait_for(task, timeout=cfg.timeout)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling() > 0:
                # Cancelled from outside (shutdown, test teardown) — propagate.
                task.cancel()
                raise
            return False
        except BaseException:
            logger.debug("MCP reconnect failed: %s", server_name, exc_info=True)
            return False
        return server_name in self._sessions

    def _mark_degraded(self, server: str, error: str) -> None:
        self._last_errors[server] = error

    async def call(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        """Call one tool on one server and return its parsed payload.

        A dead session (missing, timed out, or failed mid-call) triggers a
        single reconnect + a single retry, so a server that drops between
        health checks answers the next query instead of staying dead until
        the worker process restarts.

        A failure is counted in ``mcp_call_failures{server}`` before it is
        raised (best-effort — the metrics never swallow the error).
        """
        try:
            return await self._call(server, tool, arguments, timeout=timeout)
        except ToolCallError:
            # ToolCallError is also the base of TransientToolCallError, so
            # every failed call is counted exactly once, per server.
            if self._metrics is not None:
                self._metrics.mcp_call_failed(server)
            raise

    async def _call(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        """The retrying call loop (see :meth:`call`); failures are domain errors."""
        cfg = self._settings.mcp_servers.get(server)
        session = await self._ensure_session(server, cfg)
        for attempt in (1, 2):
            try:
                result = await asyncio.wait_for(session.call_tool(tool, arguments), timeout=timeout)
            except asyncio.CancelledError:
                raise
            except TimeoutError as exc:
                if attempt == 2:
                    self._mark_degraded(server, f"timeout wywołania ({timeout}s)")
                    raise TransientToolCallError(
                        f"Timeout wywołania narzędzia: {server}/{tool}"
                    ) from exc
                session = await self._recover(server, cfg, f"timeout wywołania ({timeout}s)")
                # Backoff + jitter before the single retry (CLAUDE.md) — an
                # immediate retry lands in the same outage window.
                await asyncio.sleep(backoff_delay(0))
                continue
            except Exception as exc:
                # The workflow degrades to "no sources" on any tool failure — a single
                # transient mapping keeps callers simple (CLAUDE.md: retry keys off TransientError).
                if attempt == 2:
                    self._mark_degraded(server, str(exc))
                    raise TransientToolCallError(
                        f"Wywołanie narzędzia niepowodzone: {server}/{tool}: {exc}"
                    ) from exc
                session = await self._recover(server, cfg, str(exc))
                # Backoff + jitter before the single retry (CLAUDE.md) — an
                # immediate retry lands in the same outage window.
                await asyncio.sleep(backoff_delay(0))
                continue
            if _result_field(result, "isError", "is_error"):
                raise ToolCallError(f"Narzędzie zwróciło błąd: {server}/{tool}")
            self._last_errors.pop(server, None)
            return _parse_mcp_result(result)

    def status(self) -> ToolStatus:
        return ToolStatus(
            connected=sorted(self._sessions),
            startup_errors=list(self._startup_errors),
            degraded=dict(self._last_errors),
        )
