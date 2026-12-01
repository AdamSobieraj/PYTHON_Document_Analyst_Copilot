"""Unit: run_query error contract.

A failure during first-time setup (context/checkpointer/MCP/graph — e.g.
the broker restarting before this process's first task) must surface as
the generic error with failure metrics, not as a raw vendor traceback in
the Celery result (CLAUDE.md: adapters raise domain errors, the delivery
layer stays thin).
"""

from __future__ import annotations

from typing import Any

import pytest

import iso_insight.workers.tasks as tasks_mod
from tests.fakes.metrics import FakeMetrics

GENERIC_ERROR = "Analiza nie została zakończona"


class _PendingResult:
    """Stands in for AsyncResult: no result-backend roundtrip in unit tests."""

    state = "PENDING"


def test_run_query_setup_failure_yields_generic_error_and_metrics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = FakeMetrics()
    monkeypatch.setattr(tasks_mod, "_metrics", metrics)
    monkeypatch.setattr(tasks_mod, "AsyncResult", lambda *args, **kwargs: _PendingResult())

    def _setup_broken() -> Any:
        raise ConnectionError("broker down")

    monkeypatch.setattr(tasks_mod, "_ensure_ready", _setup_broken)

    result = tasks_mod.run_query.apply(
        kwargs={
            "query": "Wymagania pacs.002?",
            "user_id": "unit-test",
            "permissions": ["read_iso"],
            "thread_id": "unit-test-thread",
        }
    )
    with pytest.raises(RuntimeError, match=GENERIC_ERROR):
        result.get()

    assert metrics.task_failed_count == 1
    assert metrics.task_durations  # the failed run is timed like a normal one


class _StubTracing:
    def flush(self) -> None:
        pass


class _NoOpServer:
    def stop(self) -> None:
        pass


def test_teardown_closes_the_llm_client(monkeypatch: pytest.MonkeyPatch) -> None:
    # The LLM adapter owns an httpx client — process teardown must release
    # it (the port's close() exists for exactly this; before that it was
    # never called and the connection sat open until process exit).
    closed: list[str] = []

    class _RecordingLLM:
        async def close(self) -> None:
            closed.append("llm")

    class _Ctx:
        llm = _RecordingLLM()
        tracing = _StubTracing()
        checkpointer = None

    monkeypatch.setattr(tasks_mod, "_ctx", _Ctx())
    monkeypatch.setattr(tasks_mod, "_metrics_server", _NoOpServer())
    tasks_mod._teardown()
    assert closed == ["llm"]
