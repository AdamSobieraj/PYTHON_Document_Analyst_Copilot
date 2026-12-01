"""Unit tests: the API endpoints against a faked TaskQueue (no broker).

Covers the poll contract: SUCCESS carries the top-level ``thread_id`` (the
continuation handle for multi-turn conversations), a SUCCESS without a
renderable payload is a 500 (never a silent empty success), FAILURE
carries the error text, and /agent/health reports degraded tools.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import iso_insight.api.main as api_main
from iso_insight.schemas.mcp import ToolStatus
from iso_insight.schemas.queue import TaskState
from tests.fakes.queue import FakeTaskQueue

VALID_RESULT: dict[str, Any] = {
    "final_answer": "Wiadomość pacs.002 przenosi polecenia płatności SEPA.",
    "audit_status": "ok",
    "confidence": 0.9,
    "sources": [],
    "audit_log": [{"event": "final"}],
    "thread_id": "thread-123",
    "version": {
        "spec_hash": "sha256:abc",
        "pipeline_version": "1.0.0",
        "prompt_versions": {"draft_answer": 1},
        "created_at": "2026-12-01T00:00:00+00:00",
    },
}


@pytest.fixture
def api_env(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, FakeTaskQueue]:
    queue = FakeTaskQueue()
    monkeypatch.setattr(api_main, "_queue", queue)
    return TestClient(api_main.api), queue


def test_success_carries_top_level_thread_id(api_env: tuple[TestClient, FakeTaskQueue]) -> None:
    client, queue = api_env
    queue.states["t-1"] = TaskState(state="SUCCESS", result=dict(VALID_RESULT))
    body = client.get("/agent/tasks/t-1").json()
    assert body["status"] == "SUCCESS"
    assert body["thread_id"] == "thread-123"
    assert body["result"]["thread_id"] == "thread-123"


def test_success_without_payload_is_a_500(api_env: tuple[TestClient, FakeTaskQueue]) -> None:
    # The queue adapter maps non-dict payloads to None: a finished task
    # whose result cannot be rendered must not look like an empty success.
    client, queue = api_env
    queue.states["t-2"] = TaskState(state="SUCCESS", result=None)
    response = client.get("/agent/tasks/t-2")
    assert response.status_code == 500
    assert "nieprawidłowy" in response.json()["detail"]


def test_malformed_payload_is_a_500(api_env: tuple[TestClient, FakeTaskQueue]) -> None:
    client, queue = api_env
    queue.states["t-3"] = TaskState(state="SUCCESS", result={"final_answer": "bez reszty pól"})
    response = client.get("/agent/tasks/t-3")
    assert response.status_code == 500
    assert "nieprawidłowy" in response.json()["detail"]


def test_failure_carries_the_error_text(api_env: tuple[TestClient, FakeTaskQueue]) -> None:
    client, queue = api_env
    queue.states["t-4"] = TaskState(state="FAILURE", error="Analiza nie została zakończona.")
    body = client.get("/agent/tasks/t-4").json()
    assert body["status"] == "FAILURE"
    assert body["error"] == "Analiza nie została zakończona."
    assert body["result"] is None


def test_unknown_task_is_a_404(api_env: tuple[TestClient, FakeTaskQueue]) -> None:
    # No record in the result backend (id never submitted, or the record
    # expired) is a 404 — not an eternal QUEUED the client polls forever.
    client, _ = api_env
    response = client.get("/agent/tasks/never-submitted")
    assert response.status_code == 404
    assert response.json()["detail"] == "Nieznane zadanie."


def test_freshly_submitted_task_reports_queued(api_env: tuple[TestClient, FakeTaskQueue]) -> None:
    # A just-queued task has a record (the submit-time seed) → 200 QUEUED,
    # never a 404.
    client, queue = api_env
    task_id = queue.submit("iso_insight.run_query", kwargs={"query": "q"})
    body = client.get(f"/agent/tasks/{task_id}").json()
    assert body["status"] == "QUEUED"
    assert body["result"] is None
    assert body["thread_id"] is None


def test_agent_health_aggregates_degraded(api_env: tuple[TestClient, FakeTaskQueue]) -> None:
    client, queue = api_env
    queue.worker_statuses["iso_insight@worker-1"] = ToolStatus(
        connected=["rag_default"],
        degraded={"rag_default": "timeout wywołania (30s)"},
    )
    body = client.get("/agent/health").json()
    assert body["status"] == "degraded"
    assert body["connected"] == ["rag_default"]
    assert body["degraded"] == {"rag_default": "timeout wywołania (30s)"}
