"""Unit tests for the API rate limiter (pure sliding-window logic)."""

from __future__ import annotations

import pytest

from iso_insight.api.rate_limit import SlidingWindowLimiter


def test_allows_up_to_the_limit() -> None:
    limiter = SlidingWindowLimiter(limit=3, window_seconds=60.0)
    assert [limiter.allow("10.0.0.1") for _ in range(3)] == [True, True, True]
    assert limiter.allow("10.0.0.1") is False


def test_blocked_until_the_window_slides() -> None:
    clock = [0.0]
    limiter = SlidingWindowLimiter(limit=2, window_seconds=10.0, now=lambda: clock[0])
    assert limiter.allow("ip") and limiter.allow("ip")
    assert not limiter.allow("ip")
    clock[0] = 9.0
    assert not limiter.allow("ip")
    clock[0] = 10.0  # hits at t=0 have fully left the window
    assert limiter.allow("ip")


def test_keys_are_independent() -> None:
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60.0)
    assert limiter.allow("a")
    assert not limiter.allow("a")
    assert limiter.allow("b")
    assert limiter.allow("c")


def test_rejected_calls_are_not_counted() -> None:
    clock = [0.0]
    limiter = SlidingWindowLimiter(limit=1, window_seconds=100.0, now=lambda: clock[0])
    assert limiter.allow("ip")
    assert not limiter.allow("ip")
    clock[0] = 50.0  # the single counted hit (t=0) is still in the window
    assert not limiter.allow("ip")
    clock[0] = 100.0
    assert limiter.allow("ip")


def test_long_dead_keys_are_dropped() -> None:
    clock = [0.0]
    limiter = SlidingWindowLimiter(limit=1, window_seconds=1.0, now=lambda: clock[0])
    limiter.allow("gone")
    clock[0] = 10.0
    limiter.allow("fresh")
    assert "gone" not in limiter._hits
    assert "fresh" in limiter._hits


def test_limit_must_be_positive() -> None:
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit=0, window_seconds=60.0)


def test_settings_defaults() -> None:
    from iso_insight.config import Settings

    s = Settings(_env_file=None)
    assert s.api_rate_limit == 60
    assert s.api_rate_window_seconds == 3600.0


def test_settings_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    from iso_insight.config import Settings

    monkeypatch.setenv("API_RATE_LIMIT", "5")
    monkeypatch.setenv("API_RATE_WINDOW_SECONDS", "300")
    s = Settings(_env_file=None)
    assert s.api_rate_limit == 5
    assert s.api_rate_window_seconds == 300.0
