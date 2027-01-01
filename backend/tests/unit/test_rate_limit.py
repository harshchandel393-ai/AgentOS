import math

import pytest
from fastapi import HTTPException

from app.core import rate_limit
from app.core.config import settings
from app.core.rate_limit import (
    APPROVAL_SCOPE,
    AUTH_SCOPE,
    EXECUTION_SCOPE,
    InMemoryRateLimiter,
    _enforce,
    _limits_for,
    client_rate_limit,
    user_rate_limit,
)


class Clock:
    """Controllable monotonic clock for deterministic window tests."""

    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now


def test_first_request_is_allowed():
    limiter = InMemoryRateLimiter()

    allowed, retry_after = limiter.check(
        scope="s",
        identity="i",
        limit=3,
        window_seconds=60,
    )

    assert allowed is True
    assert retry_after == 0.0


def test_requests_within_limit_are_allowed():
    limiter = InMemoryRateLimiter()

    results = [
        limiter.check(scope="s", identity="i", limit=3, window_seconds=60)
        for _ in range(3)
    ]

    assert all(allowed for allowed, _ in results)


def test_request_beyond_limit_is_denied_with_retry_after():
    limiter = InMemoryRateLimiter()

    for _ in range(3):
        limiter.check(scope="s", identity="i", limit=3, window_seconds=60)

    allowed, retry_after = limiter.check(
        scope="s",
        identity="i",
        limit=3,
        window_seconds=60,
    )

    assert allowed is False
    assert 0.0 < retry_after <= 60.0


def test_window_expiry_allows_again(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(rate_limit.time, "monotonic", clock)
    limiter = InMemoryRateLimiter()

    for _ in range(2):
        limiter.check(scope="s", identity="i", limit=2, window_seconds=60)

    denied, _ = limiter.check(
        scope="s",
        identity="i",
        limit=2,
        window_seconds=60,
    )
    assert denied is False

    clock.now += 61

    allowed, retry_after = limiter.check(
        scope="s",
        identity="i",
        limit=2,
        window_seconds=60,
    )
    assert allowed is True
    assert retry_after == 0.0


def test_identities_are_isolated():
    limiter = InMemoryRateLimiter()

    limiter.check(scope="s", identity="a", limit=1, window_seconds=60)

    allowed, _ = limiter.check(
        scope="s",
        identity="b",
        limit=1,
        window_seconds=60,
    )

    assert allowed is True


def test_scopes_are_isolated():
    limiter = InMemoryRateLimiter()

    limiter.check(scope="one", identity="i", limit=1, window_seconds=60)

    allowed, _ = limiter.check(
        scope="two",
        identity="i",
        limit=1,
        window_seconds=60,
    )

    assert allowed is True


def test_reset_clears_windows():
    limiter = InMemoryRateLimiter()

    limiter.check(scope="s", identity="i", limit=1, window_seconds=60)
    denied, _ = limiter.check(
        scope="s",
        identity="i",
        limit=1,
        window_seconds=60,
    )
    assert denied is False

    limiter.reset()

    allowed, _ = limiter.check(
        scope="s",
        identity="i",
        limit=1,
        window_seconds=60,
    )
    assert allowed is True


@pytest.mark.parametrize(
    "scope",
    [AUTH_SCOPE, EXECUTION_SCOPE, APPROVAL_SCOPE],
)
def test_limits_for_known_scopes(scope):
    limit, window = _limits_for(scope)

    assert isinstance(limit, int)
    assert isinstance(window, int)
    assert limit > 0
    assert window > 0


def test_limits_for_unknown_scope_raises():
    with pytest.raises(ValueError, match="Unknown rate limit scope"):
        _limits_for("does-not-exist")


def test_client_rate_limit_rejects_unknown_scope():
    with pytest.raises(ValueError, match="Unknown rate limit scope"):
        client_rate_limit("nope")


def test_user_rate_limit_rejects_unknown_scope():
    with pytest.raises(ValueError, match="Unknown rate limit scope"):
        user_rate_limit("nope")


def test_enforce_is_noop_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_MAX_REQUESTS", 1)

    for _ in range(5):
        _enforce(EXECUTION_SCOPE, "user:1")


def test_enforce_is_noop_when_limit_non_positive(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_MAX_REQUESTS", 0)

    for _ in range(5):
        _enforce(EXECUTION_SCOPE, "user:1")


def test_enforce_raises_429_with_retry_after_header(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_MAX_REQUESTS", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_WINDOW_SECONDS", 60)

    rate_limit.reset_rate_limit_state()
    _enforce(EXECUTION_SCOPE, "user:1")

    with pytest.raises(HTTPException) as exc_info:
        _enforce(EXECUTION_SCOPE, "user:1")

    assert exc_info.value.status_code == 429
    retry_after = exc_info.value.headers["Retry-After"]
    assert int(retry_after) >= 1
    assert int(retry_after) <= math.ceil(60)
