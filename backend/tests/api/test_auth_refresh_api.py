import hashlib
import uuid
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.refresh_token import RefreshToken

PASSWORD = "Refresh-Test-2026!"


async def _register_and_login(client) -> dict:
    email = f"refresh-{uuid.uuid4().hex[:10]}@example.com"

    register = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Refresh Tester",
            "email": email,
            "password": PASSWORD,
        },
    )
    assert register.status_code == 201
    user_id = register.json()["id"]

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert login.status_code == 200

    return {
        "user_id": user_id,
        "access_token": login.json()["access_token"],
        "refresh_token": login.cookies.get(settings.REFRESH_COOKIE_NAME),
        "login_response": login,
    }


async def _tokens_for_user(db_session, user_id: str) -> list[RefreshToken]:
    result = await db_session.scalars(
        select(RefreshToken).where(RefreshToken.user_id == UUID(user_id))
    )
    return list(result.all())


# ---------------------------------------------------------------------------
# Login issues a refresh cookie
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_login_issues_httponly_strict_refresh_cookie(client, db_session):
    session = await _register_and_login(client)

    refresh_token = session["refresh_token"]
    assert refresh_token

    set_cookie = session["login_response"].headers.get("set-cookie", "")
    assert settings.REFRESH_COOKIE_NAME in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=strict" in set_cookie

    records = await _tokens_for_user(db_session, session["user_id"])
    assert len(records) == 1

    # The plaintext is never persisted; only its SHA-256 hash is.
    stored = records[0]
    assert stored.token_hash != refresh_token
    assert stored.token_hash == hashlib.sha256(
        refresh_token.encode("utf-8")
    ).hexdigest()
    assert stored.revoked_at is None


# ---------------------------------------------------------------------------
# Refresh rotates the token
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_rotates_token_and_returns_new_access_token(
    client, db_session
):
    session = await _register_and_login(client)
    old_refresh = session["refresh_token"]

    refreshed = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )

    assert refreshed.status_code == 200
    body = refreshed.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]

    new_refresh = refreshed.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert new_refresh and new_refresh != old_refresh

    records = await _tokens_for_user(db_session, session["user_id"])
    assert len(records) == 2

    revoked = [r for r in records if r.revoked_at is not None]
    active = [r for r in records if r.revoked_at is None]
    assert len(revoked) == 1
    assert len(active) == 1
    assert revoked[0].replaced_by_id == active[0].id


@pytest.mark.asyncio
async def test_refreshed_access_token_is_usable(client):
    session = await _register_and_login(client)
    old_refresh = session["refresh_token"]

    refreshed = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert refreshed.status_code == 200

    me = await client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {refreshed.json()['access_token']}"
        },
    )

    assert me.status_code == 200
    assert me.json()["id"] == session["user_id"]


# ---------------------------------------------------------------------------
# Replay detection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_replaying_rotated_token_revokes_entire_chain(
    client, db_session
):
    session = await _register_and_login(client)
    old_refresh = session["refresh_token"]

    first = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert first.status_code == 200
    new_refresh = first.cookies.get(settings.REFRESH_COOKIE_NAME)

    # Replaying the already-rotated token is rejected...
    replay = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["message"] == (
        "Refresh token could not be validated."
    )

    # ...and invalidates the whole active chain for that user.
    chained = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": new_refresh},
    )
    assert chained.status_code == 401

    records = await _tokens_for_user(db_session, session["user_id"])
    assert len(records) == 2
    assert all(record.revoked_at is not None for record in records)


# ---------------------------------------------------------------------------
# Missing / unknown tokens
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_without_token_returns_401(client):
    response = await client.post("/api/v1/auth/refresh")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["error"]["message"] == (
        "A refresh token is required."
    )


@pytest.mark.asyncio
async def test_refresh_with_unknown_token_returns_401(client):
    response = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": "not-a-real-token"},
    )

    assert response.status_code == 401
    assert response.json()["error"]["message"] == (
        "Refresh token could not be validated."
    )


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_logout_revokes_token_and_clears_cookie(client, db_session):
    session = await _register_and_login(client)
    refresh_token = session["refresh_token"]

    logout = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
    )

    assert logout.status_code == 200
    assert logout.json() == {"ok": True}

    records = await _tokens_for_user(db_session, session["user_id"])
    assert len(records) == 1
    assert records[0].revoked_at is not None

    # The revoked token can no longer be exchanged.
    refreshed = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refreshed.status_code == 401


@pytest.mark.asyncio
async def test_logout_is_idempotent(client):
    session = await _register_and_login(client)
    refresh_token = session["refresh_token"]

    first = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
    )
    second = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
    )
    third = await client.post("/api/v1/auth/logout")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 200
    assert second.json() == {"ok": True}
    assert third.json() == {"ok": True}
