"""Run the accuracy eval against manually annotated fixtures (live LLM + MCP).

One command (CLAUDE.md):

    make eval            # or: uv run python eval/run_eval.py

Process settings (LLM endpoint/keys, MCP servers) come from the
environment/.env via :mod:`iso_insight.config`; run-level knobs come from
the profiled config (``--prof`` / ``APP_PROFILE``, e.g. the per-fixture
timeout). The pipeline runs in-process — no broker, no worker — with a
unique thread per fixture.

Writes ``eval/reports/eval_<UTC stamp>.{md,json}`` and exits 0 only when
every fixture passes (1 = some fixture failed, 2 = setup error). Reports
never contain the generated answers or document content (privacy rule).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from eval.core import FixtureReport, FixtureSpec, load_fixtures, render_json, render_markdown
from iso_insight.bootstrap import build_context
from iso_insight.config import Settings, get_settings
from iso_insight.config_loader import get_settings as get_run_config
from iso_insight.pipeline.stages import RECURSION_LIMIT, build_workflow
from iso_insight.schemas.workflow import WorkflowState

logger = logging.getLogger("iso_insight.eval")

DEFAULT_FIXTURES = Path(__file__).resolve().parent / "fixtures"
DEFAULT_REPORTS = Path(__file__).resolve().parent / "reports"

# Steered by the profiled config (config/default.yaml, "eval" section).
DEFAULT_TIMEOUT_SECONDS = 900.0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    # parse_known_args on purpose: --prof/--profile is owned by the
    # profiled config loader (iso_insight.config_loader), which reads the
    # same argv itself.
    parser = argparse.ArgumentParser(description="ISO Insight accuracy eval")
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=DEFAULT_FIXTURES,
        help="a directory of *.json fixtures or a single fixture file",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_REPORTS,
        help="where the .md/.json report is written",
    )
    args, _unknown = parser.parse_known_args(argv)
    return args


async def _run_one(
    graph: Any,
    fixture: FixtureSpec,
    thread_id: str,
    timeout_seconds: float,
) -> tuple[dict[str, Any] | None, str | None]:
    """One fixture through the graph; (result, error) — never raises."""
    state: WorkflowState = {
        "query": fixture.query,
        "original_query": fixture.query,
        "retrieval_query": fixture.query,
        "user_id": fixture.user_id,
        "permissions": list(fixture.permissions),
    }
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": RECURSION_LIMIT,
    }
    try:
        raw = await asyncio.wait_for(graph.ainvoke(state, config), timeout=timeout_seconds)
        final = cast(WorkflowState, raw)
        return (
            {
                "final_answer": str(final.get("final_answer", "")),
                "audit_status": str(final.get("audit_status") or "error"),
                "confidence": float(final.get("confidence", 0.0)),
                "sources": [dict(source) for source in final.get("sources", [])],
            },
            None,
        )
    except Exception as exc:  # one bad fixture must never kill the whole run
        return None, f"{type(exc).__name__}: {exc}"


async def _run_all(
    settings: Settings, fixtures: Sequence[FixtureSpec], timeout_seconds: float
) -> list[FixtureReport]:
    ctx = build_context(settings)
    reports: list[FixtureReport] = []
    try:
        await ctx.tools.start()
        graph = build_workflow(ctx)
        run_stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        for fixture in fixtures:
            thread_id = f"eval-{run_stamp}-{fixture.id}"
            started = time.monotonic()
            result, error = await _run_one(graph, fixture, thread_id, timeout_seconds)
            report = FixtureReport.from_run(fixture, result, error, time.monotonic() - started)
            reports.append(report)
            # The query is the fixture's own text (an annotation), not document content.
            verdict = "PASS" if report.passed else "FAIL"
            logger.info("[%s] %s (%.1fs)", verdict, fixture.id, report.duration_seconds)
    finally:
        try:
            await ctx.tools.stop()
        except Exception:
            logger.debug("MCP teardown failed", exc_info=True)
        ctx.tracing.flush()
    return reports


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)

    try:
        fixtures = load_fixtures(args.fixtures)
    except (OSError, ValueError) as exc:
        logger.error("Cannot load fixtures from %s: %s", args.fixtures, exc)
        return 2
    if not fixtures:
        logger.error("No fixtures found in %s", args.fixtures)
        return 2

    settings = get_settings()
    if not settings.llm_base_url or not settings.llm_api_key:
        logger.error("Eval needs a live LLM: set LLM_BASE_URL and LLM_API_KEY (.env).")
        return 2

    timeout = float(get_run_config().get("eval.timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    reports = asyncio.run(_run_all(settings, fixtures, timeout))

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    md_path = args.output_dir / f"eval_{stamp}.md"
    json_path = args.output_dir / f"eval_{stamp}.json"
    md_path.write_text(render_markdown(reports), encoding="utf-8")
    json_path.write_text(render_json(reports), encoding="utf-8")

    total = len(reports)
    passed = sum(1 for report in reports if report.passed)
    print(f"Eval: {passed}/{total} fixtures passed")
    print(f"Report: {md_path}")
    print(f"Data:   {json_path}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
