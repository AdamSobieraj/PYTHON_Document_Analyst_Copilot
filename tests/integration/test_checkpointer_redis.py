"""Integration: thread state survives a worker restart, via the real redis-broker.

Two *independent* ``AsyncRedisSaver`` instances (each = one worker process
with its own connection) run the same thread id; if the state were kept in
a per-process MemorySaver the second instance would not see the first run.
Marked ``integration`` — needs the compose broker (127.0.0.1:6380).
"""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from langgraph.checkpoint.redis import AsyncRedisSaver

from iso_insight.adapters.checkpoint.savers import build_checkpointer
from iso_insight.adapters.queue.celery_queue import CeleryTaskQueue, build_celery_app
from iso_insight.adapters.tracing.noop import NoOpTracing
from iso_insight.config import Settings
from iso_insight.pipeline.checkpoint import ensure_checkpointer_ready
from iso_insight.pipeline.context import PipelineContext
from iso_insight.pipeline.stages import RECURSION_LIMIT, build_workflow
from iso_insight.schemas.workflow import WorkflowState
from tests.fakes.llm import FakeLLM
from tests.fakes.tools import FakeToolGateway

pytestmark = pytest.mark.integration

QUERY_1 = "Jakie są wymagania ISO 20022 dla wiadomości pacs.002?"
QUERY_2 = "Wymień kolejno wymagania ISO 20022 dla wiadomości pacs.002."


def _require_broker(settings: Settings) -> None:
    # The saver connects lazily, so a missing broker would surface as a
    # connection error mid-run rather than a skip — guard it the same way
    # test_queue_real.py does (needs `make up` / the CI compose broker).
    if CeleryTaskQueue(build_celery_app(settings)).health().broker != "up":
        pytest.skip("broker (redis) niedostępny — uruchom `make up` i powtórz")


def _redis_settings() -> Settings:
    # checkpoint_url empty → falls back to CELERY_BROKER_URL (no extra service).
    return Settings(_env_file=None, checkpoint_backend="redis")


def _worker_process(settings: Settings, llm: FakeLLM, tools: FakeToolGateway) -> PipelineContext:
    """One "worker process": its own checkpointer instance, its own graph later."""
    return PipelineContext(
        settings=settings,
        llm=llm,
        tools=tools,
        tracing=NoOpTracing(),
        checkpointer=build_checkpointer(settings),
    )


def _initial_state(query: str) -> WorkflowState:
    return {
        "query": query,
        "original_query": query,
        "retrieval_query": query,
        "user_id": "checkpoint-test",
        "permissions": ["read_iso"],
    }


async def _invoke(graph: Any, state: WorkflowState, thread_id: str) -> WorkflowState:
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": RECURSION_LIMIT,
    }
    return cast(WorkflowState, await graph.ainvoke(state, config))


def test_factory_returns_async_redis_saver() -> None:
    settings = _redis_settings()
    _require_broker(settings)
    assert isinstance(build_checkpointer(settings), AsyncRedisSaver)


async def test_thread_state_survives_worker_restart(
    fake_llm: FakeLLM, fake_tools: FakeToolGateway
) -> None:
    thread_id = f"ckpt-{uuid.uuid4()}"
    settings = _redis_settings()
    _require_broker(settings)

    # Two independent "worker processes" (each: its own saver/connection).
    ctx1 = _worker_process(settings, fake_llm, fake_tools)
    await ensure_checkpointer_ready(ctx1.checkpointer)
    ctx2 = _worker_process(settings, fake_llm, fake_tools)
    await ensure_checkpointer_ready(ctx2.checkpointer)
    saver1 = ctx1.checkpointer
    saver2 = ctx2.checkpointer
    assert isinstance(saver1, AsyncRedisSaver)
    assert isinstance(saver2, AsyncRedisSaver)

    try:
        # Worker process #1 runs the thread once.
        state1 = await _invoke(build_workflow(ctx1), _initial_state(QUERY_1), thread_id)
        first_events = len(state1["audit_log"])
        assert first_events > 0
        assert state1["final_answer"]

        # "Restart": the second independent instance must continue the
        # same thread (a per-process MemorySaver would not see run #1).
        state2 = await _invoke(build_workflow(ctx2), _initial_state(QUERY_2), thread_id)

        # A per-process MemorySaver would start the log over on the new
        # instance; a persisted one accumulates the events of both runs.
        assert len(state2["audit_log"]) > first_events
        assert state2["final_answer"]
    finally:
        # Best-effort cleanup: the broker is shared (noeviction; it also
        # carries the Celery queue), so drop the thread instead of leaving
        # its full checkpoint history for the TTL (24 h), and close both
        # savers' clients (each stands for one worker process).
        for saver in (saver1, saver2):
            try:
                await saver.adelete_thread(thread_id)
                await saver.__aexit__(None, None, None)
            except Exception:
                pass
