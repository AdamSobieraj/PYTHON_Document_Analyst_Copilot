"""The LLM adapter's retry budget: LLM_MAX_RETRIES = retries *after* attempt 1.

The setting is documented as a retry budget (and .env.example ships 3), so
with N set the adapter must make N + 1 attempts in total — not N.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import pytest

from iso_insight.adapters.llm.openai_compatible import OpenAICompatibleLLM
from iso_insight.adapters.tracing.noop import NoOpTracing
from iso_insight.config import Settings
from iso_insight.exceptions import TransientLLMError
from iso_insight.schemas.llm import LLMMessage


@pytest.mark.parametrize(
    ("max_retries", "expected_attempts"),
    [(0, 1), (1, 2), (3, 4)],
)
async def test_retry_budget_is_retries_plus_first_attempt(
    max_retries: int,
    expected_attempts: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(llm_max_retries=max_retries, llm_base_url="", _env_file=None)
    llm = OpenAICompatibleLLM(settings, NoOpTracing())
    calls = 0

    async def _fail(
        messages: Sequence[LLMMessage], temperature: float | None
    ) -> tuple[str, dict[str, int] | None]:
        nonlocal calls
        calls += 1
        raise TransientLLMError("symulacja awarii (503)")

    async def _no_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(llm, "_chat_http", _fail)
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    with pytest.raises(TransientLLMError):
        await llm.chat([LLMMessage(role="user", content="test")])
    assert calls == expected_attempts
