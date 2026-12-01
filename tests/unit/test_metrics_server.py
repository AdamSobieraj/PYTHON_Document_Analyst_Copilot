"""Unit: the embedded worker metrics HTTP server (stdlib, pull model)."""

from __future__ import annotations

import socket
import urllib.error
import urllib.request

from iso_insight.adapters.metrics.prometheus import PrometheusMetrics
from iso_insight.workers.metrics_server import MetricsHttpServer


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _get(port: int, path: str) -> tuple[int, str, str]:
    """(status, content_type, body) for one GET; 4xx/5xx are returned, not raised."""
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            body = response.read().decode()
            return response.status, response.headers.get("Content-Type", ""), body
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("Content-Type", ""), error.read().decode()


def test_metrics_endpoint_serves_the_exposition() -> None:
    metrics = PrometheusMetrics()
    metrics.task_completed("ok")
    server = MetricsHttpServer(metrics, host="127.0.0.1", port=_free_port())
    assert server.start() is True
    try:
        status, content_type, body = _get(server.bound_port or 0, "/metrics")
        assert status == 200
        assert content_type == metrics.content_type
        assert 'audit_status="ok"' in body
    finally:
        server.stop()


def test_unknown_path_is_404() -> None:
    server = MetricsHttpServer(PrometheusMetrics(), host="127.0.0.1", port=_free_port())
    assert server.start() is True
    try:
        status, _, _ = _get(server.bound_port or 0, "/nope")
        assert status == 404
    finally:
        server.stop()


def test_recordings_after_start_are_visible_on_the_next_scrape() -> None:
    metrics = PrometheusMetrics()
    server = MetricsHttpServer(metrics, host="127.0.0.1", port=_free_port())
    assert server.start() is True
    try:
        metrics.task_submitted()
        _, _, body = _get(server.bound_port or 0, "/metrics")
        assert "iso_insight_tasks_submitted_total 1.0" in body
    finally:
        server.stop()


def test_start_fails_closed_when_the_port_is_taken() -> None:
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    blocker.listen(1)
    server = MetricsHttpServer(PrometheusMetrics(), host="127.0.0.1", port=port)
    try:
        assert server.start() is False
        assert server.bound_port is None
    finally:
        blocker.close()
        server.stop()


def test_port_zero_disables_the_server() -> None:
    server = MetricsHttpServer(PrometheusMetrics(), port=0)
    assert server.start() is False
    assert server.bound_port is None
    server.stop()  # idempotent


def test_stop_releases_the_port() -> None:
    server = MetricsHttpServer(PrometheusMetrics(), host="127.0.0.1", port=_free_port())
    assert server.start() is True
    port = server.bound_port
    server.stop()
    assert server.bound_port is None
    with socket.socket() as check:
        check.bind(("127.0.0.1", port or 0))
