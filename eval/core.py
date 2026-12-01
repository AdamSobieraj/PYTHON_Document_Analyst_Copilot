"""Pure logic of the accuracy eval: fixture schema, checks, reports.

No infrastructure here (pydantic + stdlib only), so it runs under
``make check`` in any environment. The live runner (:mod:`eval.run_eval`)
is the thin delivery layer on top: it runs the real pipeline per fixture
and feeds the results into these functions.

Privacy (CLAUDE.md): reports carry fixture ids, verdicts and check
details — never the generated answers or document content.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class ExpectSpec(BaseModel):
    """What a correct answer for one fixture must look like.

    All fields are optional; an empty spec means "the run must complete
    without error" (no content expectations).
    """

    audit_status: list[str] | None = None
    min_sources: int | None = Field(default=None, ge=0)
    source_types: list[str] | None = None
    must_mention: list[str] | None = None


class FixtureSpec(BaseModel):
    """One manually annotated evaluation case (a JSON file in ``eval/fixtures/``)."""

    id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    user_id: str = "eval-user"
    permissions: list[str] = Field(default_factory=lambda: ["read"])
    expect: ExpectSpec = Field(default_factory=ExpectSpec)


def load_fixtures(path: Path) -> list[FixtureSpec]:
    """All ``*.json`` fixtures in *path* (or a single file), sorted by name.

    Raises :class:`ValueError` (JSON) or :class:`~pydantic.ValidationError`
    (schema) — the runner reports which file is at fault.
    """
    files = [path] if path.is_file() else sorted(path.glob("*.json"))
    fixtures: list[FixtureSpec] = []
    for file in files:
        raw: Any = json.loads(file.read_text(encoding="utf-8"))
        fixtures.append(FixtureSpec.model_validate(raw))
    return fixtures


@dataclass(frozen=True)
class CheckResult:
    """One named expectation, with a human-readable detail line."""

    name: str
    passed: bool
    detail: str


def check_result(result: Mapping[str, Any], expect: ExpectSpec) -> tuple[CheckResult, ...]:
    """Evaluate one run result (the dict the worker returns) against *expect*.

    Never raises: a missing or oddly typed field is a failed check with a
    detail, not an exception.
    """
    checks: list[CheckResult] = []

    if expect.audit_status:
        status = str(result.get("audit_status") or "")
        checks.append(
            CheckResult(
                name="audit_status",
                passed=status in expect.audit_status,
                detail=f"got {status!r}, expected one of {expect.audit_status}",
            )
        )

    if expect.min_sources is not None:
        sources = result.get("sources")
        count = len(sources) if isinstance(sources, list) else 0
        checks.append(
            CheckResult(
                name="min_sources",
                passed=count >= expect.min_sources,
                detail=f"got {count} sources, expected >= {expect.min_sources}",
            )
        )

    if expect.source_types:
        sources = result.get("sources")
        types: set[str] = set()
        if isinstance(sources, list):
            for source in sources:
                if isinstance(source, Mapping) and source.get("source_type"):
                    types.add(str(source["source_type"]))
        missing = [t for t in expect.source_types if t not in types]
        checks.append(
            CheckResult(
                name="source_types",
                passed=not missing,
                detail=(
                    f"missing types {missing}; got {sorted(types)}"
                    if missing
                    else f"all expected types present: {sorted(types)}"
                ),
            )
        )

    if expect.must_mention:
        answer = str(result.get("final_answer") or "").lower()
        missing = [term for term in expect.must_mention if term.lower() not in answer]
        checks.append(
            CheckResult(
                name="must_mention",
                passed=not missing,
                detail=(
                    f"answer lacks: {missing}"
                    if missing
                    else f"all {len(expect.must_mention)} terms present"
                ),
            )
        )

    if not checks:
        return (
            CheckResult(
                name="completed",
                passed=True,
                detail="no expectations declared; the run completed",
            ),
        )
    return tuple(checks)


@dataclass(frozen=True)
class FixtureReport:
    """The outcome of one fixture run (privacy-safe: no answer content)."""

    fixture_id: str
    query: str
    passed: bool
    duration_seconds: float
    audit_status: str | None
    confidence: float | None
    source_count: int
    checks: tuple[CheckResult, ...]
    error: str | None

    @classmethod
    def from_run(
        cls,
        fixture: FixtureSpec,
        result: Mapping[str, Any] | None,
        error: str | None,
        duration_seconds: float,
    ) -> FixtureReport:
        if error is not None or result is None:
            return cls(
                fixture_id=fixture.id,
                query=fixture.query,
                passed=False,
                duration_seconds=duration_seconds,
                audit_status=None,
                confidence=None,
                source_count=0,
                checks=(),
                error=error,
            )
        sources = result.get("sources")
        confidence_raw: Any = result.get("confidence")
        try:
            confidence = float(confidence_raw) if confidence_raw is not None else None
        except (TypeError, ValueError):
            confidence = None
        status = str(result.get("audit_status") or "")
        checks = check_result(result, fixture.expect)
        return cls(
            fixture_id=fixture.id,
            query=fixture.query,
            passed=all(check.passed for check in checks),
            duration_seconds=duration_seconds,
            audit_status=status or None,
            confidence=confidence,
            source_count=len(sources) if isinstance(sources, list) else 0,
            checks=checks,
            error=None,
        )


def render_markdown(reports: Sequence[FixtureReport]) -> str:
    """The human-readable report (a table + per-fixture check details)."""
    total = len(reports)
    passed = sum(1 for report in reports if report.passed)
    overall = "PASS" if total > 0 and passed == total else "FAIL"
    lines = [
        "# ISO Insight — accuracy eval report",
        "",
        f"- Overall: **{overall}**",
        f"- Fixtures: {total}, passed: {passed}, failed: {total - passed}",
        "",
        "| Fixture | Verdict | audit_status | confidence | sources | duration (s) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for report in reports:
        confidence = f"{report.confidence:.2f}" if report.confidence is not None else "—"
        lines.append(
            f"| {report.fixture_id} | {'PASS' if report.passed else 'FAIL'} "
            f"| {report.audit_status or '—'} | {confidence} "
            f"| {report.source_count} | {report.duration_seconds:.2f} |"
        )
    for report in reports:
        lines += ["", f"## {report.fixture_id}", "", f"> {report.query}", ""]
        if report.error is not None:
            lines.append(f"- **error:** {report.error}")
        for check in report.checks:
            lines.append(f"- {'PASS' if check.passed else 'FAIL'} `{check.name}` — {check.detail}")
    lines.append("")
    return "\n".join(lines)


def render_json(reports: Sequence[FixtureReport]) -> str:
    """The machine-readable report (summary + one entry per fixture)."""
    total = len(reports)
    passed = sum(1 for report in reports if report.passed)
    payload = {
        "summary": {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "all_passed": total > 0 and passed == total,
        },
        "reports": [
            {
                "fixture_id": report.fixture_id,
                "query": report.query,
                "passed": report.passed,
                "duration_seconds": round(report.duration_seconds, 3),
                "audit_status": report.audit_status,
                "confidence": report.confidence,
                "source_count": report.source_count,
                "error": report.error,
                "checks": [
                    {"name": check.name, "passed": check.passed, "detail": check.detail}
                    for check in report.checks
                ],
            }
            for report in reports
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
