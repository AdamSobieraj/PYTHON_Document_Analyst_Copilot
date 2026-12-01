"""Port: runtime metrics (Prometheus is one adapter behind this).

Recorded at the delivery boundaries (API endpoints, worker tasks) and in
the tool gateway — never inside domain logic. Which backend is used is a
composition-root decision (``METRICS_ENABLED``); when disabled, the no-op
adapter keeps the same call sites cheap and side-effect free.

Label values are low-cardinality by construction: the fixed audit-status,
guardrail-reason and MCP-server sets — never user data, never task ids.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class Metrics(ABC):
    """Best-effort runtime metrics. Record calls must never raise."""

    @property
    @abstractmethod
    def enabled(self) -> bool:
        """True when a real backend records (False for the no-op adapter)."""

    @property
    @abstractmethod
    def content_type(self) -> str:
        """MIME type of :meth:`render` output (the exposition format)."""

    @abstractmethod
    def task_submitted(self) -> None:
        """A query was accepted onto the queue (API boundary)."""

    @abstractmethod
    def task_completed(self, audit_status: str) -> None:
        """A run finished; the label is the low-cardinality audit status."""

    @abstractmethod
    def task_failed(self) -> None:
        """A run raised before producing a result."""

    @abstractmethod
    def task_duration(self, seconds: float) -> None:
        """Wall-clock time of one run."""

    @abstractmethod
    def guardrail_blocked(self, reason: str) -> None:
        """An input was blocked; the label is the fixed block-reason set."""

    @abstractmethod
    def rate_limit_rejected(self) -> None:
        """A submission was rejected by the per-IP rate limit."""

    @abstractmethod
    def mcp_call_failed(self, server: str) -> None:
        """A tool call ultimately failed; the label is the server name."""

    @abstractmethod
    def render(self) -> bytes:
        """Every recorded metric in the exposition format."""
