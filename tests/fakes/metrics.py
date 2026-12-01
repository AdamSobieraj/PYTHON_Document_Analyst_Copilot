"""In-memory Metrics fake: records every call so tests can assert on it."""

from __future__ import annotations

from collections import Counter

from iso_insight.ports.metrics import Metrics


class FakeMetrics(Metrics):
    def __init__(self) -> None:
        self.task_submitted_count = 0
        self.completed: Counter[str] = Counter()
        self.task_failed_count = 0
        self.task_durations: list[float] = []
        self.guardrail_blocks: Counter[str] = Counter()
        self.rate_limit_rejections = 0
        self.mcp_call_failures: Counter[str] = Counter()

    @property
    def enabled(self) -> bool:
        return True

    @property
    def content_type(self) -> str:
        return "text/plain; charset=utf-8"

    def task_submitted(self) -> None:
        self.task_submitted_count += 1

    def task_completed(self, audit_status: str) -> None:
        self.completed[audit_status] += 1

    def task_failed(self) -> None:
        self.task_failed_count += 1

    def task_duration(self, seconds: float) -> None:
        self.task_durations.append(seconds)

    def guardrail_blocked(self, reason: str) -> None:
        self.guardrail_blocks[reason] += 1

    def rate_limit_rejected(self) -> None:
        self.rate_limit_rejections += 1

    def mcp_call_failed(self, server: str) -> None:
        self.mcp_call_failures[server] += 1

    def render(self) -> bytes:
        return b"# fake metrics\n"
