"""Unit tests: the Celery adapter aggregates the full worker tool status.

The worker's ``mcp_status`` reply carries ``degraded`` (connected servers
whose last tool call failed); the adapter must not drop it on its way into
the :class:`ToolStatus` schema, or ``/agent/health`` would report "ok" for
a worker that is actually degraded.
"""

from __future__ import annotations

from typing import Any

import pytest
from celery import Celery

from iso_insight.adapters.queue.celery_queue import CeleryTaskQueue, build_celery_app
from iso_insight.config import Settings


class _StubControl:
    """Stands in for ``app.control``: returns one prepared broadcast reply."""

    def __init__(self, reply: Any) -> None:
        self._reply = reply

    def broadcast(self, *args: Any, **kwargs: Any) -> Any:
        return self._reply


def _stub_broadcast(monkeypatch: pytest.MonkeyPatch, reply: Any) -> None:
    # ``app.control`` builds a fresh object on every access, so patch the
    # property on the class, not a single instance.
    monkeypatch.setattr(Celery, "control", property(lambda self: _StubControl(reply)))


@pytest.fixture
def queue(settings: Settings) -> CeleryTaskQueue:
    return CeleryTaskQueue(build_celery_app(settings))


def test_worker_tool_status_carries_degraded(
    queue: CeleryTaskQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    # broadcast(reply=True) answers with a list of dicts, one per worker.
    _stub_broadcast(
        monkeypatch,
        [
            {
                "iso_insight@worker-1": {
                    "connected": ["rag_default"],
                    "startup_errors": [],
                    "degraded": {"rag_default": "timeout wywołania (30s)"},
                }
            }
        ],
    )
    status = queue.worker_tool_status()["iso_insight@worker-1"]
    assert status.connected == ["rag_default"]
    assert status.startup_errors == []
    assert status.degraded == {"rag_default": "timeout wywołania (30s)"}


def test_worker_tool_status_defaults_degraded_to_empty(
    queue: CeleryTaskQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_broadcast(
        monkeypatch,
        [{"iso_insight@worker-1": {"connected": ["rag_default"], "startup_errors": []}}],
    )
    status = queue.worker_tool_status()["iso_insight@worker-1"]
    assert status.degraded == {}
