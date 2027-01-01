from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app


@pytest.mark.asyncio
async def test_me_without_token_returns_401():
    db = AsyncMock()

    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/api/v1/auth/me")

        assert response.status_code == 401
        assert response.json()["error"]["message"] == (
            "Invalid or missing authentication token."
        )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_me_with_invalid_token_returns_401():
    db = AsyncMock()

    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": "Bearer invalid.token.value"},
            )

        assert response.status_code == 401
        assert response.json()["error"]["message"] == (
            "Invalid or missing authentication token."
        )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_me_with_valid_token_returns_user():
    db = AsyncMock()
    user_id = uuid4()

    user = SimpleNamespace(
        id=user_id,
        full_name="AgentOS Admin",
        email="admin@example.com",
        is_active=True,
        is_verified=False,
    )

    db.scalar.return_value = user

    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db

    token = create_access_token(subject=str(user_id))

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )

        assert response.status_code == 200
        assert response.json() == {
            "id": str(user_id),
            "full_name": "AgentOS Admin",
            "email": "admin@example.com",
            "is_active": True,
            "is_verified": False,
        }
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_register_user_success(monkeypatch):
    user_id = uuid4()

    user = SimpleNamespace(
        id=user_id,
        full_name="Test Admin",
        email="testadmin@example.com",
        is_active=True,
        is_verified=False,
    )

    register_mock = AsyncMock(return_value=user)
    monkeypatch.setattr(
        "app.api.v1.endpoints.auth.register_user",
        register_mock,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Test Admin",
                "email": "testadmin@example.com",
                "password": "Test-Password-2026!",
            },
        )

    assert response.status_code == 201
    assert response.json() == {
        "id": str(user_id),
        "full_name": "Test Admin",
        "email": "testadmin@example.com",
        "is_active": True,
        "is_verified": False,
    }
    register_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_register_duplicate_email_returns_409(monkeypatch):
    register_mock = AsyncMock(
        side_effect=ValueError(
            "An account with this email already exists."
        )
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.auth.register_user",
        register_mock,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Existing User",
                "email": "admin@example.com",
                "password": "Test-Password-2026!",
            },
        )

    assert response.status_code == 409
    assert response.json()["error"]["message"] == (
        "An account with this email already exists."
    )


@pytest.mark.asyncio
async def test_login_success(monkeypatch):
    token = "test-access-token"

    login_mock = AsyncMock(return_value=token)
    monkeypatch.setattr(
        "app.api.v1.endpoints.auth.authenticate_user",
        login_mock,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": "admin@example.com",
                "password": "Test-Password-2026!",
            },
        )

    assert response.status_code == 200
    assert response.json() == {
        "access_token": token,
        "token_type": "bearer",
    }
    login_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_login_with_wrong_password_returns_401(monkeypatch):
    login_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(
        "app.api.v1.endpoints.auth.authenticate_user",
        login_mock,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": "admin@example.com",
                "password": "Wrong-Password-2026!",
            },
        )

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid email or password."
    assert response.headers["www-authenticate"] == "Bearer"
