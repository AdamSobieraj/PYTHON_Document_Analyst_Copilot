"""Unit tests: the Celery adapter against a stubbed broker/backend.

Covers the worker tool-status aggregation (the ``mcp_status`` reply carries
``degraded``; a pidbox handler that crashes answers ``{"error": ...}`` and
must surface in ``startup_errors``, not look healthy), and the
submit/poll contract (the submit-time PENDING seed is what makes a
just-queued task distinguishable from an unknown or expired id).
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


class _StubBackend:
    """Stands in for ``app.backend``: records writes, serves one prepared meta.

    The default meta is the dict the backend *fabricates* for an id it has
    never seen: ``{'status': 'PENDING', 'result': None}`` — no ``task_id``.
    """

    def __init__(self, meta: dict[str, Any] | None = None) -> None:
        self.stored: list[tuple[str, Any, str]] = []
        self._meta = meta if meta is not None else {"status": "PENDING", "result": None}

    def remove_pending_result(self, result: Any) -> None:
        """No-op: ``AsyncResult.__del__`` calls it on the backend."""

    def store_result(
        self, task_id: str, result: Any, state: str, *args: Any, **kwargs: Any
    ) -> None:
        self.stored.append((task_id, result, state))

    def get_task_meta(self, task_id: str, cache: bool = True) -> dict[str, Any]:
        return dict(self._meta)


def _stub_backend(monkeypatch: pytest.MonkeyPatch, app: Celery, backend: _StubBackend) -> None:
    # ``Celery.backend`` returns ``_backend_cache`` when it is set — patch
    # that plain instance attribute, not the ``_backend`` property (whose
    # setter rejects the ``None`` monkeypatch restores on undo).
    monkeypatch.setattr(app, "_backend_cache", backend)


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


def test_worker_tool_status_records_a_pidbox_handler_error(
    queue: CeleryTaskQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    # When the worker's mcp_status handler raises, kombu answers
    # {'error': repr(exc)} instead of the status payload — surface it in
    # startup_errors instead of reporting an empty (healthy) status.
    _stub_broadcast(
        monkeypatch,
        [
            {
                "iso_insight@worker-1": {"error": "ValueError('boom')"},
                "iso_insight@worker-2": {
                    "connected": ["rag_default"],
                    "startup_errors": [],
                    "degraded": {},
                },
            }
        ],
    )
    statuses = queue.worker_tool_status()
    assert statuses["iso_insight@worker-1"].connected == []
    assert statuses["iso_insight@worker-1"].startup_errors == [
        "iso_insight@worker-1: status handler error: ValueError('boom')"
    ]
    assert statuses["iso_insight@worker-2"].connected == ["rag_default"]


def test_submit_seeds_a_pending_record_before_publish(
    queue: CeleryTaskQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The PENDING seed must be written *before* the publish (a fast worker
    # may write STARTED right after pickup — the seed must not race it),
    # and the id returned to the API must be the published one (202 → poll).
    app = queue._app
    backend = _StubBackend()
    _stub_backend(monkeypatch, app, backend)
    sent: dict[str, Any] = {}

    def _send_task(name: str, *args: Any, **kwargs: Any) -> Any:
        sent.update(kwargs)
        return None

    monkeypatch.setattr(app, "send_task", _send_task)
    task_id = queue.submit("iso_insight.run_query", kwargs={"query": "q"})
    assert backend.stored == [(task_id, None, "PENDING")]
    assert sent["task_id"] == task_id
    assert sent["kwargs"] == {"query": "q"}


def test_task_state_without_a_record_is_an_unknown_pending(
    queue: CeleryTaskQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The backend fabricates PENDING meta for ids it has never seen
    # (never submitted, or the record expired after task_result_expires)
    # — the API must be able to tell that from a real, just-queued task.
    _stub_backend(monkeypatch, queue._app, _StubBackend())
    state = queue.task_state("ghost-id")
    assert state.state == "PENDING"
    assert state.known is False


def test_task_state_with_a_stored_record_is_known(
    queue: CeleryTaskQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The submit-time seed — like every worker-written meta — carries the
    # task_id: that is what makes the task known.
    meta = {"task_id": "seeded-id", "status": "PENDING", "result": None}
    _stub_backend(monkeypatch, queue._app, _StubBackend(meta))
    state = queue.task_state("seeded-id")
    assert state.state == "PENDING"
    assert state.known is True
