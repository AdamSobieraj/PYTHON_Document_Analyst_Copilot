"""Metrics port contract: fake, no-op and Prometheus adapters share guarantees.

Recording must never raise into the request/task path (metrics are
best-effort observability), and an exposition must be available in every
implementation. CLAUDE.md: one contract suite per port, parameterized
over every implementation.
"""

from __future__ import annotations

import pytest

from iso_insight.adapters.metrics.noop import NoOpMetrics
from iso_insight.adapters.metrics.prometheus import PrometheusMetrics
from iso_insight.ports.metrics import Metrics
from tests.fakes.metrics import FakeMetrics


@pytest.fixture(params=["fake", "noop", "prometheus"])
def metrics(request: pytest.FixtureRequest) -> Metrics:
    if request.param == "fake":
        return FakeMetrics()
    if request.param == "noop":
        return NoOpMetrics()
    return PrometheusMetrics()


def test_enabled_is_a_bool(metrics: Metrics) -> None:
    assert isinstance(metrics.enabled, bool)


def test_real_backends_enabled_noop_disabled() -> None:
    assert FakeMetrics().enabled is True
    assert PrometheusMetrics().enabled is True
    assert NoOpMetrics().enabled is False


def test_content_type_looks_like_a_mime_type(metrics: Metrics) -> None:
    assert "/" in metrics.content_type


def test_every_record_call_never_raises(metrics: Metrics) -> None:
    metrics.task_submitted()
    metrics.task_completed("ok")
    metrics.task_failed()
    metrics.task_duration(12.5)
    metrics.guardrail_blocked("pii_detected")
    metrics.rate_limit_rejected()
    metrics.mcp_call_failed("rag_default")


def test_all_label_variants_never_raise(metrics: Metrics) -> None:
    # The fixed, low-cardinality label sets (see the port docstring).
    for status in ("ok", "high_confidence", "low_confidence", "escalation_required"):
        metrics.task_completed(status)
    for reason in ("empty_query", "pii_detected", "possible_prompt_injection"):
        metrics.guardrail_blocked(reason)
    for server in ("rag_default", "rag_iso20022", "rag_iso8583", "jira", "confluence"):
        metrics.mcp_call_failed(server)


def test_render_returns_bytes(metrics: Metrics) -> None:
    assert isinstance(metrics.render(), bytes)
