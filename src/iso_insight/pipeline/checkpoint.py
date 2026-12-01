"""Checkpointer factory: where the workflow's thread state is kept.

Backends (``Settings.checkpoint_backend``):

- ``memory`` (default) — per-process :class:`MemorySaver`; the state is
  lost when the worker process restarts.
- ``redis`` — the official LangGraph Redis saver; the state is shared
  across worker processes and survives restarts (CLAUDE.md: shared state
  is persisted and reloaded per process). The saver connects eagerly at
  construction, so the factory may only run where the broker is up
  (the worker) — never at API import time.
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from iso_insight.config import Settings


def build_checkpointer(settings: Settings) -> BaseCheckpointSaver[Any]:
    """The thread-state saver selected by ``CHECKPOINT_BACKEND``."""
    backend = settings.checkpoint_backend
    if backend == "memory":
        return MemorySaver()
    if backend == "redis":
        from langgraph.checkpoint.redis import RedisSaver

        url = settings.checkpoint_url or settings.celery_broker_url
        if not url:
            raise ValueError(
                "CHECKPOINT_BACKEND=redis requires CHECKPOINT_URL (or CELERY_BROKER_URL)"
            )
        # The redis_url constructor keeps this module free of a direct
        # `redis` import (import-linter: the domain never imports infra libs).
        # TTL in minutes, refreshed on read — bounds Redis growth while
        # keeping an active thread alive.
        return RedisSaver(
            redis_url=url,
            ttl={"default_ttl": settings.checkpoint_ttl_minutes, "refresh_on_read": True},
        )
    raise ValueError(f"Nieznany CHECKPOINT_BACKEND: {backend}")
