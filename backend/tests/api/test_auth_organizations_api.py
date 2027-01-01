import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User


async def _make_user(db_session) -> User:
    user = User(
        full_name="Organizations Tester",
        email=f"orgs-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def _make_organization(db_session, *, is_active: bool = True) -> Organization:
    organization = Organization(
        name="Organizations Test Org",
        slug=f"orgs-test-{uuid.uuid4().hex[:10]}",
        is_active=is_active,
    )
    db_session.add(organization)
    await db_session.flush()
    return organization


def _headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


@pytest.mark.asyncio
async def test_organizations_requires_authentication(client):
    response = await client.get("/api/v1/auth/organizations")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_organizations_returns_active_memberships(client, db_session):
    user = await _make_user(db_session)
    organization = await _make_organization(db_session)

    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="owner",
            is_active=True,
        )
    )
    await db_session.flush()

    response = await client.get(
        "/api/v1/auth/organizations",
        headers=_headers(user),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["id"] == str(organization.id)
    assert body[0]["slug"] == organization.slug
    assert body[0]["role"] == "owner"
    assert body[0]["is_active"] is True


@pytest.mark.asyncio
async def test_organizations_excludes_inactive_membership(client, db_session):
    user = await _make_user(db_session)
    organization = await _make_organization(db_session)

    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="viewer",
            is_active=False,
        )
    )
    await db_session.flush()

    response = await client.get(
        "/api/v1/auth/organizations",
        headers=_headers(user),
    )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_organizations_excludes_inactive_organization(client, db_session):
    user = await _make_user(db_session)
    organization = await _make_organization(db_session, is_active=False)

    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="owner",
            is_active=True,
        )
    )
    await db_session.flush()

    response = await client.get(
        "/api/v1/auth/organizations",
        headers=_headers(user),
    )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_organizations_is_isolated_to_the_caller(client, db_session):
    caller = await _make_user(db_session)
    other_user = await _make_user(db_session)

    caller_org = await _make_organization(db_session)
    other_org = await _make_organization(db_session)

    db_session.add_all(
        [
            OrganizationMembership(
                organization_id=caller_org.id,
                user_id=caller.id,
                role="owner",
                is_active=True,
            ),
            OrganizationMembership(
                organization_id=other_org.id,
                user_id=other_user.id,
                role="owner",
                is_active=True,
            ),
        ]
    )
    await db_session.flush()

    response = await client.get(
        "/api/v1/auth/organizations",
        headers=_headers(caller),
    )

    assert response.status_code == 200
    returned_ids = {row["id"] for row in response.json()}
    assert returned_ids == {str(caller_org.id)}
    assert str(other_org.id) not in returned_ids
