"""Unit: the Prometheus adapter's exposition output (names, labels, values)."""

from __future__ import annotations

import re

from iso_insight.adapters.metrics.prometheus import (
    EXPOSITION_CONTENT_TYPE,
    PrometheusMetrics,
)


def _value(body: str, name: str, labels: dict[str, str] | None = None) -> str | None:
    """The value of one sample, e.g. ``_value(body, "iso_insight_tasks_submitted_total")``."""
    if labels:
        rendered = ",".join(f'{key}="{re.escape(value)}"' for key, value in sorted(labels.items()))
        pattern = rf"^{re.escape(name)}\{{{rendered}\}} (\S+)"
    else:
        pattern = rf"^{re.escape(name)} (\S+)$"
    match = re.search(pattern, body, flags=re.MULTILINE)
    return match.group(1) if match is not None else None


def test_counters_expose_namespaced_names() -> None:
    metrics = PrometheusMetrics()
    metrics.task_submitted()
    metrics.task_submitted()
    metrics.task_submitted()
    metrics.task_failed()
    metrics.rate_limit_rejected()
    body = metrics.render().decode()
    assert _value(body, "iso_insight_tasks_submitted_total") == "3.0"
    assert _value(body, "iso_insight_tasks_failed_total") == "1.0"
    assert _value(body, "iso_insight_rate_limit_rejections_total") == "1.0"


def test_labels_carry_low_cardinality_dimensions() -> None:
    metrics = PrometheusMetrics()
    metrics.task_completed("ok")
    metrics.task_completed("ok")
    metrics.task_completed("low_confidence")
    metrics.guardrail_blocked("pii_detected")
    metrics.mcp_call_failed("rag_default")
    body = metrics.render().decode()
    completed = "iso_insight_tasks_completed_total"
    assert _value(body, completed, {"audit_status": "ok"}) == "2.0"
    assert _value(body, completed, {"audit_status": "low_confidence"}) == "1.0"
    assert _value(body, "iso_insight_guardrail_blocks_total", {"reason": "pii_detected"}) == "1.0"
    assert _value(body, "iso_insight_mcp_call_failures_total", {"server": "rag_default"}) == "1.0"


def test_duration_histogram_buckets() -> None:
    metrics = PrometheusMetrics()
    metrics.task_duration(42.0)
    body = metrics.render().decode()
    # 42s falls into the le="60.0" bucket (and every wider one), never le="30.0".
    assert _value(body, "iso_insight_task_duration_bucket", {"le": "60.0"}) == "1.0"
    assert _value(body, "iso_insight_task_duration_bucket", {"le": "30.0"}) == "0.0"
    assert _value(body, "iso_insight_task_duration_bucket", {"le": "+Inf"}) == "1.0"
    assert _value(body, "iso_insight_task_duration_sum") == "42.0"
    assert _value(body, "iso_insight_task_duration_count") == "1.0"


def test_content_type_is_the_prometheus_exposition() -> None:
    assert PrometheusMetrics().content_type == EXPOSITION_CONTENT_TYPE


def test_instances_do_not_share_a_registry() -> None:
    # A private CollectorRegistry: one instance's metrics never leak into another.
    first = PrometheusMetrics()
    second = PrometheusMetrics()
    first.task_submitted()
    first_body = first.render().decode()
    second_body = second.render().decode()
    assert _value(first_body, "iso_insight_tasks_submitted_total") == "1.0"
    # The un-observed counter is exposed as 0.0 in the private registry.
    assert _value(second_body, "iso_insight_tasks_submitted_total") == "0.0"
