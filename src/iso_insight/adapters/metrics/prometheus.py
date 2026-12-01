"""Prometheus adapter for the :class:`Metrics` port.

Owns a private :class:`CollectorRegistry` (never the process-wide default,
so independent instances cannot collide). Metric names are namespaced
with ``iso_insight_``; label values are low-cardinality by construction
(audit status, block reason, server name).
"""

from __future__ import annotations

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

from iso_insight.ports.metrics import Metrics

# Prometheus text exposition format (stable since 0.0.4).
EXPOSITION_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

# Runs take seconds to tens of minutes (soft limit 2400s) — the library's
# millisecond-scale default buckets would all land in +Inf.
DURATION_BUCKETS = (1.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0, 3600.0)


class PrometheusMetrics(Metrics):
    """In-process Prometheus registry with the iso_insight metric set."""

    def __init__(self) -> None:
        self._registry = CollectorRegistry(auto_describe=True)
        self._tasks_submitted = Counter(
            "iso_insight_tasks_submitted",
            "Queries accepted onto the queue.",
            registry=self._registry,
        )
        self._tasks_completed = Counter(
            "iso_insight_tasks_completed",
            "Runs finished, by audit status.",
            labelnames=("audit_status",),
            registry=self._registry,
        )
        self._tasks_failed = Counter(
            "iso_insight_tasks_failed",
            "Runs that failed before a result.",
            registry=self._registry,
        )
        self._task_duration = Histogram(
            "iso_insight_task_duration",
            "Wall-clock time of one run (seconds).",
            buckets=DURATION_BUCKETS,
            registry=self._registry,
        )
        self._guardrail_blocks = Counter(
            "iso_insight_guardrail_blocks",
            "Inputs blocked by guardrails, by reason.",
            labelnames=("reason",),
            registry=self._registry,
        )
        self._rate_limit_rejections = Counter(
            "iso_insight_rate_limit_rejections",
            "Submissions rejected by rate limiting.",
            registry=self._registry,
        )
        self._mcp_call_failures = Counter(
            "iso_insight_mcp_call_failures",
            "Tool calls that failed, by server.",
            labelnames=("server",),
            registry=self._registry,
        )

    @property
    def enabled(self) -> bool:
        return True

    @property
    def content_type(self) -> str:
        return EXPOSITION_CONTENT_TYPE

    def task_submitted(self) -> None:
        self._tasks_submitted.inc()

    def task_completed(self, audit_status: str) -> None:
        self._tasks_completed.labels(audit_status=audit_status).inc()

    def task_failed(self) -> None:
        self._tasks_failed.inc()

    def task_duration(self, seconds: float) -> None:
        self._task_duration.observe(seconds)

    def guardrail_blocked(self, reason: str) -> None:
        self._guardrail_blocks.labels(reason=reason).inc()

    def rate_limit_rejected(self) -> None:
        self._rate_limit_rejections.inc()

    def mcp_call_failed(self, server: str) -> None:
        self._mcp_call_failures.labels(server=server).inc()

    def render(self) -> bytes:
        return generate_latest(self._registry)
