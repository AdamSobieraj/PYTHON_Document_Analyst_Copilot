"""Unit tests for result versioning.

CLAUDE.md: results are versioned — they carry the spec hash, prompt
versions and pipeline version, and re-processing creates a NEW result.
The hash must be deterministic and change when anything that changes
the answer changes (query, behavior settings, prompt version, version).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from iso_insight.config import Settings
from iso_insight.pipeline.versioning import (
    PROMPT_NAMES,
    compute_spec_hash,
    pipeline_version,
    prompt_versions,
    result_version,
)
from iso_insight.schemas.api import QueryResult, ResultVersion


def test_pipeline_version_is_nonempty() -> None:
    assert pipeline_version()


def test_prompt_versions_covers_all_prompt_names() -> None:
    versions = prompt_versions()
    assert set(versions) == set(PROMPT_NAMES)
    assert all(isinstance(v, int) and v >= 1 for v in versions.values())


def test_spec_hash_is_deterministic(settings: Settings) -> None:
    query = "Jakie są wymagania ISO 20022 dla wiadomości pacs.002?"
    assert compute_spec_hash(settings, query) == compute_spec_hash(settings, query)


def test_spec_hash_is_a_sha256_hex(settings: Settings) -> None:
    digest = compute_spec_hash(settings, "pytanie")
    assert len(digest) == 64
    assert int(digest, 16) >= 0


def test_spec_hash_changes_with_query(settings: Settings) -> None:
    assert compute_spec_hash(settings, "pytanie A") != compute_spec_hash(settings, "pytanie B")


def test_spec_hash_changes_with_behavior_settings(settings: Settings) -> None:
    changed = Settings(_env_file=None, max_iterations=settings.max_iterations + 1)
    query = "pytanie"
    assert compute_spec_hash(settings, query) != compute_spec_hash(changed, query)


def test_spec_hash_ignores_non_behavior_settings(settings: Settings) -> None:
    # Endpoints/credentials do not change the answer — they must not
    # change the spec hash either (it is not a secret fingerprint).
    changed = Settings(_env_file=None, llm_base_url="http://other:9999", llm_api_key="x")
    query = "pytanie"
    assert compute_spec_hash(settings, query) == compute_spec_hash(changed, query)


def test_result_version_carries_spec_and_prompts(settings: Settings) -> None:
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    version = result_version(settings, "pytanie", now=now)
    assert version.created_at == now.isoformat()
    assert version.pipeline_version == pipeline_version()
    assert version.prompt_versions == prompt_versions()
    assert version.spec_hash == compute_spec_hash(settings, "pytanie")


def test_result_version_defaults_to_current_time(settings: Settings) -> None:
    version = result_version(settings, "pytanie")
    assert datetime.fromisoformat(version.created_at).tzinfo is not None


def test_query_result_requires_version_block() -> None:
    # version deliberately missing — the block must be required
    with pytest.raises(ValidationError):
        QueryResult(  # type: ignore[call-arg]
            final_answer="a",
            audit_status="ok",
            confidence=0.9,
            sources=[],
            audit_log=[],
            thread_id="t-1",
        )

    version = ResultVersion(
        spec_hash="0" * 64,
        pipeline_version="0.1.0",
        prompt_versions={"draft_answer": 1},
        created_at="2026-01-01T00:00:00+00:00",
    )
    result = QueryResult(
        final_answer="a",
        audit_status="ok",
        confidence=0.9,
        sources=[],
        audit_log=[],
        thread_id="t-1",
        version=version,
    )
    assert result.version.spec_hash == "0" * 64
    assert result.version.prompt_versions == {"draft_answer": 1}
