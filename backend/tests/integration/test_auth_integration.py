from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.security import decode_access_token
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User


@pytest.mark.asyncio
async def test_registration_creates_user_organization_and_membership(
    client,
    db_session,
):
    email = f"register-{uuid4().hex}@example.com"

    response = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Integration Admin",
            "email": email,
            "password": "Integration-Test-2026!",
        },
    )

    assert response.status_code == 201
    response_data = response.json()

    user = await db_session.scalar(
        select(User).where(User.email == email)
    )

    assert user is not None
    assert str(user.id) == response_data["id"]
    assert user.full_name == "Integration Admin"
    assert user.is_active is True
    assert user.hashed_password != "Integration-Test-2026!"

    organization = await db_session.scalar(
        select(Organization).where(
            Organization.name == "Integration Admin's Organization"
        )
    )

    assert organization is not None

    membership = await db_session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.organization_id == organization.id,
        )
    )

    assert membership is not None
    assert membership.role == "owner"
    assert membership.is_active is True


@pytest.mark.asyncio
async def test_duplicate_email_registration_returns_409(client):
    email = f"duplicate-{uuid4().hex}@example.com"

    payload = {
        "full_name": "Duplicate Test",
        "email": email,
        "password": "Integration-Test-2026!",
    }

    first_response = await client.post(
        "/api/v1/auth/register",
        json=payload,
    )

    second_response = await client.post(
        "/api/v1/auth/register",
        json=payload,
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 409
    assert second_response.json()["error"]["message"] == (
        "An account with this email already exists."
    )


@pytest.mark.asyncio
async def test_login_and_authenticated_me_with_real_database(client):
    email = f"login-{uuid4().hex}@example.com"
    password = "Integration-Test-2026!"

    registration_response = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Login Integration",
            "email": email,
            "password": password,
        },
    )

    assert registration_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": password,
        },
    )

    assert login_response.status_code == 200

    token = login_response.json()["access_token"]
    payload = decode_access_token(token)

    assert payload["sub"] == registration_response.json()["id"]

    me_response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert me_response.status_code == 200
    assert me_response.json()["id"] == registration_response.json()["id"]
    assert me_response.json()["email"] == email
    assert me_response.json()["full_name"] == "Login Integration"


@pytest.mark.asyncio
async def test_login_with_wrong_password_returns_401(client):
    email = f"wrong-password-{uuid4().hex}@example.com"

    registration_response = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Wrong Password Test",
            "email": email,
            "password": "Correct-Password-2026!",
        },
    )

    assert registration_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": "Incorrect-Password-2026!",
        },
    )

    assert login_response.status_code == 401
    assert login_response.json()["error"]["message"] == (
        "Invalid email or password."
    )
    assert login_response.headers["www-authenticate"] == "Bearer"
