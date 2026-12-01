"""Concrete checkpoint savers (CLAUDE.md: infra bindings live in adapters).

The domain only sees the ``BaseCheckpointSaver`` interface (the lifecycle
helpers in :mod:`iso_insight.pipeline.checkpoint`); which concrete saver is
built is decided here, from ``Settings.checkpoint_backend``.

Backends:

- ``memory`` (default) — per-process :class:`MemorySaver`; the state is
  lost when the worker process restarts.
- ``redis`` — the official LangGraph Redis saver (the ``AsyncRedisSaver``
  variant: the workflow runs via ``ainvoke``, which drives the saver's
  async API); the state is shared across worker processes and survives
  restarts (CLAUDE.md: shared state is persisted and reloaded per
  process).

Redis backend notes:

- The server needs the RedisJSON + RediSearch modules — the saver stores
  checkpoints with ``JSON.*`` and searches them with ``FT.*`` commands.
  Compose ships ``redis/redis-stack-server`` as the broker for exactly
  this reason (a plain redis image fails with ``unknown command
  'JSON.SET'``).
- Construction is cheap (lazy connection), but the owning process must
  call :func:`iso_insight.pipeline.checkpoint.ensure_checkpointer_ready`
  once, before the first ``ainvoke`` — the saver creates its search
  indexes and binds the running event loop there (its documented
  contract) — and
  :func:`iso_insight.pipeline.checkpoint.close_checkpointer` at process
  shutdown, to release its client.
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
        # AsyncRedisSaver: the workflow runs via ``ainvoke`` (async), which
        # drives the saver's async API — the sync ``RedisSaver`` in
        # langgraph-checkpoint-redis>=0.6 only implements sync methods.
        # TTL in minutes, refreshed on read — bounds Redis growth while
        # keeping an active thread alive.
        from langgraph.checkpoint.redis import AsyncRedisSaver

        url = settings.checkpoint_url or settings.celery_broker_url
        if not url:
            raise ValueError(
                "CHECKPOINT_BACKEND=redis requires CHECKPOINT_URL (or CELERY_BROKER_URL)"
            )
        return AsyncRedisSaver(
            redis_url=url,
            ttl={"default_ttl": settings.checkpoint_ttl_minutes, "refresh_on_read": True},
        )
    raise ValueError(f"Nieznany CHECKPOINT_BACKEND: {backend}")
