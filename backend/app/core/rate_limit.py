"""Configurable request rate limiting.

This is an **in-memory, per-process** limiter. It protects a single backend
process from request floods but does *not* coordinate across multiple
processes or hosts. For distributed deployments, replace
``InMemoryRateLimiter`` with a shared backend (for example Redis) while
keeping the same dependency interface. See ``README.md`` for the documented
limitation.
"""

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.models.user import User

AUTH_SCOPE = "auth"
EXECUTION_SCOPE = "execution"
APPROVAL_SCOPE = "approval"

_SCOPE_NAMES = frozenset({AUTH_SCOPE, EXECUTION_SCOPE, APPROVAL_SCOPE})


@dataclass
class _Window:
    window_start: float
    count: int


class InMemoryRateLimiter:
    """A fixed-window counter keyed by (scope, identity).

    A fixed window keeps memory bounded to one entry per active key and is
    adequate for the documented single-process deployment model.
    """

    def __init__(self) -> None:
        self._windows: dict[tuple[str, str], _Window] = {}
        self._lock = threading.Lock()

    def check(
        self,
        *,
        scope: str,
        identity: str,
        limit: int,
        window_seconds: float,
    ) -> tuple[bool, float]:
        """Record a request and report whether it is within the limit.

        Returns ``(allowed, retry_after_seconds)``. ``retry_after_seconds`` is
        only meaningful when ``allowed`` is ``False``.
        """

        now = time.monotonic()
        key = (scope, identity)

        with self._lock:
            window = self._windows.get(key)

            if window is None or (
                now - window.window_start >= window_seconds
            ):
                self._windows[key] = _Window(window_start=now, count=1)
                return True, 0.0

            if window.count >= limit:
                retry_after = window_seconds - (now - window.window_start)
                return False, max(retry_after, 0.0)

            window.count += 1
            return True, 0.0

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()


_limiter = InMemoryRateLimiter()


def reset_rate_limit_state() -> None:
    """Clear all in-memory rate-limit windows (used by tests)."""

    _limiter.reset()


def _limits_for(scope: str) -> tuple[int, int]:
    if scope == AUTH_SCOPE:
        return (
            settings.RATE_LIMIT_AUTH_MAX_REQUESTS,
            settings.RATE_LIMIT_AUTH_WINDOW_SECONDS,
        )

    if scope == EXECUTION_SCOPE:
        return (
            settings.RATE_LIMIT_EXECUTION_MAX_REQUESTS,
            settings.RATE_LIMIT_EXECUTION_WINDOW_SECONDS,
        )

    if scope == APPROVAL_SCOPE:
        return (
            settings.RATE_LIMIT_APPROVAL_MAX_REQUESTS,
            settings.RATE_LIMIT_APPROVAL_WINDOW_SECONDS,
        )

    raise ValueError(f"Unknown rate limit scope: {scope}")


def _enforce(scope: str, identity: str) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return

    limit, window_seconds = _limits_for(scope)

    if limit <= 0 or window_seconds <= 0:
        return

    allowed, retry_after = _limiter.check(
        scope=scope,
        identity=identity,
        limit=limit,
        window_seconds=window_seconds,
    )

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please retry later.",
            headers={"Retry-After": str(max(math.ceil(retry_after), 1))},
        )


def client_rate_limit(scope: str) -> Callable:
    """Rate limit by client IP (used for unauthenticated endpoints)."""

    if scope not in _SCOPE_NAMES:
        raise ValueError(f"Unknown rate limit scope: {scope}")

    async def dependency(request: Request) -> None:
        client = request.client
        host = client.host if client is not None else "unknown"
        _enforce(scope, f"ip:{host}")

    return dependency


def user_rate_limit(scope: str) -> Callable:
    """Rate limit by authenticated user id."""

    if scope not in _SCOPE_NAMES:
        raise ValueError(f"Unknown rate limit scope: {scope}")

    async def dependency(
        user: User = Depends(get_current_user),
    ) -> None:
        _enforce(scope, f"user:{user.id}")

    return dependency
