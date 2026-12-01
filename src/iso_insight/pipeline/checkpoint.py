"""Checkpointer factory: where the workflow's thread state is kept.

Backends (``Settings.checkpoint_backend``):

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
  call :func:`ensure_checkpointer_ready` once, before the first
  ``ainvoke`` — the saver creates its search indexes and binds the
  running event loop there (its documented contract) — and
  :func:`close_checkpointer` at process shutdown, to release its client.
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from iso_insight.config import Settings


async def ensure_checkpointer_ready(checkpointer: BaseCheckpointSaver[Any] | None) -> None:
    """One-time per-process initialization before the first ``ainvoke``.

    No-op for the memory backend. The redis saver must be set up before
    first use (index creation, event-loop binding, cluster detection) —
    without it the first checkpoint write fails with "No such index".
    """
    if checkpointer is None:
        return
    # The API is not uniform across backends: only the redis saver
    # defines asetup (MemorySaver has no such method).
    setup = getattr(checkpointer, "asetup", None)
    if setup is not None:
        await setup()


async def close_checkpointer(checkpointer: BaseCheckpointSaver[Any] | None) -> None:
    """Per-process shutdown: release the saver's connections.

    No-op for the memory backend. Only the redis saver owns an async
    client worth closing (the base class defines no ``__aexit__``); it
    must run on the same event loop the saver was set up on, before that
    loop is closed.
    """
    if checkpointer is None:
        return
    aexit = getattr(checkpointer, "__aexit__", None)
    if aexit is not None:
        await aexit(None, None, None)


def build_checkpointer(settings: Settings) -> BaseCheckpointSaver[Any]:
    """The thread-state saver selected by ``CHECKPOINT_BACKEND``."""
    backend = settings.checkpoint_backend
    if backend == "memory":
        return MemorySaver()
    if backend == "redis":
        # AsyncRedisSaver: the workflow runs via ``ainvoke`` (async), which
        # drives the saver's async API — the sync ``RedisSaver`` in
        # langgraph-checkpoint-redis>=0.6 only implements sync methods.
        # The redis_url constructor keeps this module free of a direct
        # `redis` import (import-linter: the domain never imports infra libs).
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
