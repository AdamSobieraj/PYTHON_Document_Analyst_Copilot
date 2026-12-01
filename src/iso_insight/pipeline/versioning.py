"""Result versioning (CLAUDE.md: results are versioned).

Every stored result carries what makes it reproducible: the pipeline
version, the prompt versions used, and a spec hash computed over
everything that changes the answer (the query + the behavior-relevant
settings). Re-processing a query creates a NEW task and a NEW result —
this module only computes the version block, it never mutates stored
results.

Pure logic: no adapters, no I/O beyond reading the versioned prompt
files; the single source of truth for the pipeline version is the
installed ``iso-insight`` distribution.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version

from iso_insight.config import Settings
from iso_insight.llm.prompts import load_prompt
from iso_insight.schemas.api import ResultVersion

_PACKAGE_NAME = "iso-insight"

# Every prompt the workflow may load, keyed by the name used in
# ``llm/prompts/<name>_v<version>.md``. A new prompt file must be added
# here so results keep reporting the full prompt inventory.
PROMPT_NAMES: tuple[str, ...] = (
    "draft_answer",
    "gap_analysis",
    "impact_risk",
    "improve",
    "iso_parser",
    "reflector",
)


def pipeline_version() -> str:
    """The installed iso-insight package version (single source of truth)."""
    try:
        return _package_version(_PACKAGE_NAME)
    except PackageNotFoundError:  # source tree without install metadata
        return "0.0.0+local"


def prompt_versions() -> dict[str, int]:
    """The newest prompt version for every prompt the workflow uses."""
    return {name: load_prompt(name).version for name in PROMPT_NAMES}


def _behavior_fingerprint(settings: Settings) -> dict[str, object]:
    """The settings that change the answer (endpoints/credentials excluded)."""
    return {
        "max_iterations": settings.max_iterations,
        "low_confidence_threshold": settings.low_confidence_threshold,
        "llm_model": settings.llm_model,
        "llm_temperature": settings.llm_temperature,
        "llm_max_tokens": settings.llm_max_tokens,
    }


def compute_spec_hash(settings: Settings, query: str) -> str:
    """sha256 over the canonical spec: query + behavior + prompts + version."""
    spec = {
        "query": query,
        "behavior": _behavior_fingerprint(settings),
        "prompt_versions": prompt_versions(),
        "pipeline_version": pipeline_version(),
    }
    canonical = json.dumps(spec, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def result_version(settings: Settings, query: str, *, now: datetime | None = None) -> ResultVersion:
    """The version block attached to one stored result."""
    return ResultVersion(
        spec_hash=compute_spec_hash(settings, query),
        pipeline_version=pipeline_version(),
        prompt_versions=prompt_versions(),
        created_at=(now or datetime.now(UTC)).isoformat(),
    )
