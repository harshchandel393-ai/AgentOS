from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.core.dependencies import get_current_user
from app.core.security import create_access_token


@pytest.mark.asyncio
async def test_missing_token_returns_401():
    db = AsyncMock()

    with pytest.raises(HTTPException) as exc:
        await get_current_user(credentials=None, db=db)

    assert exc.value.status_code == 401
    assert exc.value.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_invalid_token_returns_401():
    db = AsyncMock()
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="invalid.token.value",
    )

    with pytest.raises(HTTPException) as exc:
        await get_current_user(credentials=credentials, db=db)

    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_expired_token_returns_401():
    db = AsyncMock()

    token = create_access_token(
        subject=str(uuid4()),
        expires_delta=timedelta(seconds=-1),
    )

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials=token,
    )

    with pytest.raises(HTTPException) as exc:
        await get_current_user(credentials=credentials, db=db)

    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_valid_token_returns_current_user():
    db = AsyncMock()
    user_id = uuid4()

    user = SimpleNamespace(
        id=user_id,
        is_active=True,
    )

    db.scalar.return_value = user

    token = create_access_token(subject=str(user_id))

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials=token,
    )

    result = await get_current_user(
        credentials=credentials,
        db=db,
    )

    assert result is user
    db.scalar.assert_awaited_once()


@pytest.mark.asyncio
async def test_inactive_user_returns_401():
    db = AsyncMock()
    user_id = uuid4()

    inactive_user = SimpleNamespace(
        id=user_id,
        is_active=False,
    )

    db.scalar.return_value = inactive_user

    token = create_access_token(subject=str(user_id))

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials=token,
    )

    with pytest.raises(HTTPException) as exc:
        await get_current_user(
            credentials=credentials,
            db=db,
        )

    assert exc.value.status_code == 401
