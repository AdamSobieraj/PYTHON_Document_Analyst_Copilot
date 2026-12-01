"""Unit: checkpointer factory — backend selection and the context default.

The redis path is covered in tests/integration (needs the compose broker);
here only the selection logic, which must not touch the network.
"""

from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import MemorySaver

from iso_insight.bootstrap import build_context
from iso_insight.config import Settings
from iso_insight.pipeline.checkpoint import build_checkpointer
from iso_insight.pipeline.context import PipelineContext
from tests.fakes.llm import FakeLLM
from tests.fakes.tools import FakeToolGateway
from tests.fakes.tracing import FakeTracing


def test_default_backend_is_memory(settings: Settings) -> None:
    assert isinstance(build_checkpointer(settings), MemorySaver)


def test_memory_backend_is_explicit() -> None:
    settings = Settings(_env_file=None, checkpoint_backend="memory")
    assert isinstance(build_checkpointer(settings), MemorySaver)


def test_unknown_backend_raises() -> None:
    settings = Settings(_env_file=None, checkpoint_backend="postgres")
    with pytest.raises(ValueError, match="CHECKPOINT_BACKEND"):
        build_checkpointer(settings)


def test_redis_backend_without_any_url_raises() -> None:
    settings = Settings(
        _env_file=None,
        checkpoint_backend="redis",
        checkpoint_url="",
        celery_broker_url="",
    )
    with pytest.raises(ValueError, match="CHECKPOINT_URL"):
        build_checkpointer(settings)


def test_pipeline_context_defaults_to_no_checkpointer(
    settings: Settings, fake_llm: FakeLLM, fake_tools: FakeToolGateway, fake_tracing: FakeTracing
) -> None:
    ctx = PipelineContext(settings=settings, llm=fake_llm, tools=fake_tools, tracing=fake_tracing)
    assert ctx.checkpointer is None


def test_build_context_does_not_build_checkpointer_by_default(
    settings: Settings,
) -> None:
    # The API process must stay broker-free (smoke test) — no saver, no connect.
    ctx = build_context(settings)
    assert ctx.checkpointer is None


def test_build_context_with_checkpointer_uses_configured_backend(
    settings: Settings,
) -> None:
    ctx = build_context(settings, with_checkpointer=True)
    assert isinstance(ctx.checkpointer, MemorySaver)
