"""Disabled metrics: the no-op implementation of the :class:`Metrics` port.

Used when ``METRICS_ENABLED`` is off — every record call is a no-op and
``render`` returns an empty exposition, so call sites stay uniform.
"""

from __future__ import annotations

from iso_insight.ports.metrics import Metrics


class NoOpMetrics(Metrics):
    @property
    def enabled(self) -> bool:
        return False

    @property
    def content_type(self) -> str:
        return "text/plain; charset=utf-8"

    def task_submitted(self) -> None:
        pass

    def task_completed(self, audit_status: str) -> None:
        pass

    def task_failed(self) -> None:
        pass

    def task_duration(self, seconds: float) -> None:
        pass

    def guardrail_blocked(self, reason: str) -> None:
        pass

    def rate_limit_rejected(self) -> None:
        pass

    def mcp_call_failed(self, server: str) -> None:
        pass

    def render(self) -> bytes:
        return b"# metrics disabled\n"
