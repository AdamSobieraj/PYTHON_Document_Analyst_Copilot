"""Unit: the pure eval core — fixture parsing, checks, report rendering.

The live runner (eval/run_eval.py) needs a real LLM + MCP; everything it
can be tested without lives here (CLAUDE.md: unit tests = pure logic).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from eval.core import (
    ExpectSpec,
    FixtureReport,
    FixtureSpec,
    check_result,
    load_fixtures,
    render_json,
    render_markdown,
)
from pydantic import ValidationError


def _fixture(**overrides: object) -> FixtureSpec:
    base: dict[str, object] = {"id": "f1", "query": "Jakie pola są obowiązkowe w pacs.008?"}
    base.update(overrides)
    return FixtureSpec.model_validate(base)


def _result(
    *,
    final_answer: str = "Odpowiedź zawiera pacs.008 i pola Dbtr oraz Amt.",
    audit_status: str = "ok",
    confidence: float = 0.9,
    sources: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "final_answer": final_answer,
        "audit_status": audit_status,
        "confidence": confidence,
        "sources": sources
        if sources is not None
        else [{"source_type": "rag_default", "source_id": "1", "quote": "q"}],
    }


# --- fixture schema ---------------------------------------------------------


def test_fixture_defaults() -> None:
    fixture = _fixture()
    assert fixture.user_id == "eval-user"
    assert fixture.permissions == ["read"]
    assert fixture.expect == ExpectSpec()


def test_fixture_rejects_missing_query() -> None:
    with pytest.raises(ValidationError):
        _fixture(query="")


def test_fixture_rejects_missing_id() -> None:
    with pytest.raises(ValidationError):
        FixtureSpec.model_validate({"query": "coś"})


# --- loading ----------------------------------------------------------------


def test_load_fixtures_from_a_directory(tmp_path: Path) -> None:
    (tmp_path / "b_second.json").write_text(
        json.dumps({"id": "b", "query": "drugi"}), encoding="utf-8"
    )
    (tmp_path / "a_first.json").write_text(
        json.dumps({"id": "a", "query": "pierwszy"}), encoding="utf-8"
    )
    (tmp_path / "readme.md").write_text("not a fixture", encoding="utf-8")
    fixtures = load_fixtures(tmp_path)
    assert [f.id for f in fixtures] == ["a", "b"]


def test_load_fixtures_from_a_single_file(tmp_path: Path) -> None:
    file = tmp_path / "one.json"
    file.write_text(json.dumps({"id": "single", "query": "jeden"}), encoding="utf-8")
    assert [f.id for f in load_fixtures(file)] == ["single"]


def test_load_fixtures_empty_directory(tmp_path: Path) -> None:
    assert load_fixtures(tmp_path) == []


def test_load_fixtures_propagates_invalid_json(tmp_path: Path) -> None:
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        load_fixtures(tmp_path)


# --- checks -----------------------------------------------------------------


def test_check_audit_status() -> None:
    expect = ExpectSpec(audit_status=["ok", "high_confidence"])
    assert check_result(_result(audit_status="ok"), expect)[0].passed is True
    failed = check_result(_result(audit_status="low_confidence"), expect)[0]
    assert failed.passed is False
    assert "low_confidence" in failed.detail


def test_check_min_sources_boundary() -> None:
    expect = ExpectSpec(min_sources=2)
    two: list[dict[str, object]] = [
        {"source_type": "rag_default", "source_id": str(i), "quote": "q"} for i in (1, 2)
    ]
    assert check_result(_result(sources=two), expect)[0].passed is True
    assert check_result(_result(sources=two[:1]), expect)[0].passed is False


def test_check_source_types_subset() -> None:
    expect = ExpectSpec(source_types=["rag_iso20022"])
    sources: list[dict[str, object]] = [
        {"source_type": "rag_iso20022", "source_id": "1", "quote": "q"},
        {"source_type": "jira", "source_id": "2", "quote": "q"},
    ]
    assert check_result(_result(sources=sources), expect)[0].passed is True
    missing = check_result(_result(sources=[sources[1]]), expect)[0]
    assert missing.passed is False
    assert "rag_iso20022" in missing.detail


def test_check_must_mention_is_case_insensitive() -> None:
    expect = ExpectSpec(must_mention=["PACS.008", "dbtr"])
    checks = check_result(_result(), expect)
    assert len(checks) == 1
    assert checks[0].passed is True
    absent = check_result(_result(final_answer="niczego nie ma"), expect)[0]
    assert absent.passed is False


def test_check_empty_expect_yields_a_passed_completion_check() -> None:
    checks = check_result(_result(), ExpectSpec())
    assert len(checks) == 1
    assert checks[0].name == "completed"
    assert checks[0].passed is True


def test_check_never_raises_on_an_empty_result() -> None:
    checks = check_result(
        {}, ExpectSpec(audit_status=["ok"], min_sources=1, source_types=["rag"], must_mention=["x"])
    )
    assert all(check.passed is False for check in checks)


# --- reports ----------------------------------------------------------------


def test_report_from_run_success() -> None:
    report = FixtureReport.from_run(
        _fixture(), _result(audit_status="ok", confidence=0.85), None, 12.5
    )
    assert report.passed is True
    assert report.audit_status == "ok"
    assert report.confidence == 0.85
    assert report.source_count == 1
    assert report.error is None
    assert report.duration_seconds == pytest.approx(12.5)


def test_report_from_run_error() -> None:
    report = FixtureReport.from_run(_fixture(), None, "RuntimeError: boom", 3.0)
    assert report.passed is False
    assert report.error == "RuntimeError: boom"
    assert report.audit_status is None
    assert report.source_count == 0


def test_report_fails_when_a_check_fails() -> None:
    fixture = _fixture(expect={"audit_status": ["ok"]})
    report = FixtureReport.from_run(fixture, _result(audit_status="escalation_required"), None, 1.0)
    assert report.passed is False


def test_render_markdown_contains_summary_and_details() -> None:
    reports = [
        FixtureReport.from_run(_fixture(id="ok_case"), _result(), None, 1.0),
        FixtureReport.from_run(_fixture(id="bad_case"), None, "TimeoutError", 2.0),
    ]
    markdown = render_markdown(reports)
    assert "passed: 1, failed: 1" in markdown
    assert "| ok_case | PASS |" in markdown
    assert "| bad_case | FAIL |" in markdown
    assert "TimeoutError" in markdown


def test_render_markdown_empty_run_is_a_fail() -> None:
    assert "FAIL" in render_markdown([])


def test_render_json_roundtrips() -> None:
    reports = [FixtureReport.from_run(_fixture(), _result(), None, 1.234)]
    payload = json.loads(render_json(reports))
    assert payload["summary"] == {"total": 1, "passed": 1, "failed": 0, "all_passed": True}
    assert payload["reports"][0]["fixture_id"] == "f1"
    assert payload["reports"][0]["checks"][0]["passed"] is True
