"""Per-process checkpointer lifecycle (the domain side of thread state).

The concrete savers are adapters — :mod:`iso_insight.adapters.checkpoint`
builds them from ``CHECKPOINT_BACKEND``. This module only knows the
``BaseCheckpointSaver`` interface and drives the two per-process lifecycle
hooks every saver must get:

- :func:`ensure_checkpointer_ready` once, before the first ``ainvoke``
  (the redis saver creates its search indexes and binds the running
  event loop there — its documented contract; no-op for memory);
- :func:`close_checkpointer` at process shutdown, to release the
  saver's client (only the redis saver owns an async client; the base
  class defines no ``__aexit__``).
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver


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
