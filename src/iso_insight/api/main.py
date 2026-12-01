"""Thin FastAPI delivery layer (no business logic — CLAUDE.md).

Endpoints build the context/queue via :mod:`iso_insight.bootstrap` and
either run pure logic (input guardrails) or submit/poll tasks through
the :class:`TaskQueue` port. The worker task is referenced by *name*
(the layers may not import each other).

Run locally: ``python -m iso_insight.api.main``. The API only submits
tasks (the graph runs in the worker), so uvicorn workers scale for
throughput — but the rate limit is an in-memory sliding window *per
worker*: N workers ≈ N × the configured limit per client IP.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from iso_insight.api.rate_limit import SlidingWindowLimiter
from iso_insight.bootstrap import build_context, build_metrics, build_task_queue
from iso_insight.config import get_settings
from iso_insight.exceptions import QueueError, TransientQueueError
from iso_insight.pipeline.guardrails import input_guardrails
from iso_insight.pipeline.versioning import pipeline_version
from iso_insight.schemas.api import QueryRequest, QueryResult, SubmitResponse, TaskStatusResponse

logger = logging.getLogger("iso_insight.api")

# The worker task is addressed by name — the API process never imports the
# worker module (same layer; the queue adapter publishes it with send_task).
RUN_QUERY_TASK_NAME = "iso_insight.run_query"

# Broker/backend unavailability is a 503 for the caller.
BROKER_DOWN_DETAIL = "Broker niedostępny. Spróbuj ponownie."
# Celery state -> API status (PENDING also means "never started").
_STATUS_MAP: dict[str, str] = {
    "PENDING": "QUEUED",
    "RECEIVED": "QUEUED",
    "STARTED": "RUNNING",
    "RETRY": "RETRYING",
    "SUCCESS": "SUCCESS",
    "FAILURE": "FAILURE",
    "REVOKED": "REVOKED",
}

_settings = get_settings()
_metrics = build_metrics(_settings)
# One metrics instance for the whole process: the endpoints record on it
# and GET /metrics scrapes it.
_context = build_context(_settings, metrics=_metrics)
_queue = build_task_queue(_settings, api_mode=True)

# The guardrails run synchronously in-process; the span is attached here,
# at the boundary, so the domain module stays tracing-free.
_run_guard = _context.tracing.observe(name="agent.input_guard")(input_guardrails)

# Boundary guard: per-IP sliding window on query submissions (429 on excess).
_rate_limiter = SlidingWindowLimiter(
    limit=_settings.api_rate_limit,
    window_seconds=_settings.api_rate_window_seconds,
)
RATE_LIMITED_DETAIL = "Limit zapytań przekroczony. Spróbuj później."

# Single source of truth: the installed iso-insight version (no drift between
# the API banner and the version block stored with every result).
api = FastAPI(title="ISO Insight API", version=pipeline_version())
router = APIRouter(prefix="/agent")


@router.post("/query", response_model=SubmitResponse, status_code=202)
def submit_query(payload: QueryRequest, request: Request) -> SubmitResponse:
    """Rate-limit, run input guardrails, then queue the analysis (202 Accepted).

    Never logs the query itself (privacy rule) — only the task id.
    """
    client_ip = request.client.host if request.client else "unknown"
    if not _rate_limiter.allow(client_ip):
        logger.warning("Rate limit exceeded for %s", client_ip)
        _metrics.rate_limit_rejected()
        raise HTTPException(status_code=429, detail=RATE_LIMITED_DETAIL)
    guard_state = _run_guard({"query": payload.query})
    if guard_state.get("blocked"):
        # The block reason is the fixed 3-value set (safe metric label).
        _metrics.guardrail_blocked(str(guard_state.get("block_reason") or "unknown"))
        raise HTTPException(
            status_code=400,
            detail=str(guard_state.get("final_answer", "Zapytanie zablokowane.")),
        )
    thread_id = payload.thread_id or str(uuid.uuid4())
    try:
        task_id = _queue.submit(
            RUN_QUERY_TASK_NAME,
            kwargs={
                "query": payload.query,
                "user_id": payload.user_id,
                "permissions": payload.permissions,
                "thread_id": thread_id,
            },
        )
    except TransientQueueError:
        logger.exception("Could not submit task for thread %s", thread_id)
        raise HTTPException(status_code=503, detail=BROKER_DOWN_DETAIL) from None
    _metrics.task_submitted()
    return SubmitResponse(
        task_id=task_id,
        thread_id=thread_id,
        status="QUEUED",
        status_url=f"/agent/tasks/{task_id}",
    )


@router.get("/tasks/{task_id}", response_model=TaskStatusResponse)
def get_task(task_id: str) -> TaskStatusResponse:
    """Poll one task; on SUCCESS the stored payload is validated as QueryResult."""
    try:
        state = _queue.task_state(task_id)
    except TransientQueueError:
        raise HTTPException(status_code=503, detail=BROKER_DOWN_DETAIL) from None

    if state.state == "PENDING" and not state.known:
        # No record in the result backend: the id was never submitted or
        # its record has expired — a 404, not an eternal QUEUED.
        raise HTTPException(status_code=404, detail="Nieznane zadanie.")

    status = _STATUS_MAP.get(state.state, state.state)

    if state.state == "SUCCESS":
        if state.result is None:
            # The queue adapter maps non-dict payloads to None: a finished
            # task with no renderable result is malformed (a stale task, a
            # backend hiccup) — report it, never a silent empty success.
            logger.error("Task %s finished SUCCESS without a result payload", task_id)
            raise HTTPException(
                status_code=500,
                detail="Wynik zadania jest nieprawidłowy. Sprawdź logi workera.",
            )
        try:
            result = QueryResult(**state.result)
        except (ValueError, TypeError):
            logger.exception("Malformed stored result for task %s", task_id)
            raise HTTPException(
                status_code=500,
                detail="Wynik zadania jest nieprawidłowy. Sprawdź logi workera.",
            ) from None
        # thread_id is repeated at the top level: it is the continuation
        # handle for multi-turn conversations.
        return TaskStatusResponse(
            task_id=task_id, status=status, result=result, thread_id=result.thread_id
        )

    if state.state == "FAILURE":
        return TaskStatusResponse(
            task_id=task_id,
            status=status,
            error=state.error or "Analiza nie została zakończona. Spróbuj ponownie.",
        )

    return TaskStatusResponse(task_id=task_id, status=status)


@router.get("/health")
def agent_health() -> dict[str, Any]:
    """MCP tool status aggregated over all workers (via the queue broadcast)."""
    try:
        statuses = _queue.worker_tool_status()
    except QueueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    connected: list[str] = []
    startup_errors: list[str] = []
    degraded: dict[str, str] = {}
    for status in statuses.values():
        for name in status.connected:
            if name not in connected:
                connected.append(name)
        startup_errors.extend(status.startup_errors)
        degraded.update(status.degraded)
    # Honest status: a server whose last tool call failed is degraded even
    # if its session is still open.
    healthy = bool(connected) and not startup_errors and not degraded
    return {
        "status": "ok" if healthy else "degraded",
        "workers": len(statuses),
        "connected": connected,
        "startup_errors": startup_errors,
        "degraded": degraded,
    }


@api.get("/metrics")
def metrics_exposition() -> Response:
    """Prometheus exposition of this (API) process — scraped, never pushed."""
    return Response(content=_metrics.render(), media_type=_metrics.content_type)


@api.get("/health")
def health() -> JSONResponse:
    """Root health: broker reachable and at least one worker answers ping."""
    queue_health = _queue.health()
    healthy = queue_health.broker == "up" and queue_health.workers > 0
    status_code = 200 if healthy else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ok" if healthy else "degraded",
            "broker": queue_health.broker,
            "workers": queue_health.workers,
        },
    )


api.include_router(router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(api, host="0.0.0.0", port=8000)
