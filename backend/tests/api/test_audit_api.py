import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.services.audit_service import record_audit_event


async def create_identity(db_session, organization, role="viewer"):
    user = User(
        full_name="Audit API Tester",
        email=f"audit-api-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=role,
            is_active=True,
        )
    )
    await db_session.flush()

    return user


async def setup_audit_context(db_session):
    organization = Organization(
        name="Audit API Organization",
        slug=f"audit-api-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    admin = await create_identity(db_session, organization, role="admin")
    member = await create_identity(db_session, organization, role="viewer")

    await record_audit_event(
        db_session,
        organization_id=organization.id,
        actor_id=admin.id,
        event_type="agent.created",
        target_type="agent",
        target_id=str(uuid.uuid4()),
        outcome="success",
        metadata={"action": "create"},
    )
    await db_session.flush()

    return organization, admin, member


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def audit_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/audit-events"


@pytest.mark.asyncio
async def test_admin_can_list_audit_events(client, db_session):
    organization, admin, _member = await setup_audit_context(db_session)

    response = await client.get(
        audit_url(organization.id),
        headers=auth_headers(admin.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["event_type"] == "agent.created"
    assert body[0]["organization_id"] == str(organization.id)
    assert body[0]["outcome"] == "success"
    assert body[0]["event_metadata"] == {"action": "create"}
    # Sensitive raw fields must never be exposed.
    assert "arguments" not in body[0]
    assert "result" not in body[0]


@pytest.mark.asyncio
async def test_member_cannot_list_audit_events(client, db_session):
    organization, _admin, member = await setup_audit_context(db_session)

    response = await client.get(
        audit_url(organization.id),
        headers=auth_headers(member.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_audit_events_require_authentication(client, db_session):
    organization, _admin, _member = await setup_audit_context(db_session)

    response = await client.get(audit_url(organization.id))

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_audit_events_filter_by_event_type(client, db_session):
    organization, admin, _member = await setup_audit_context(db_session)

    response = await client.get(
        audit_url(organization.id),
        params={"event_type": "tool.created"},
        headers=auth_headers(admin.id),
    )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_audit_events_are_organization_scoped(client, db_session):
    organization, admin, _member = await setup_audit_context(db_session)

    other_organization = Organization(
        name="Other Audit Organization",
        slug=f"other-audit-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()
    other_admin = await create_identity(
        db_session, other_organization, role="admin"
    )

    other_response = await client.get(
        audit_url(other_organization.id),
        headers=auth_headers(other_admin.id),
    )

    assert other_response.status_code == 200
    assert other_response.json() == []

    # The originating organization still sees its own event.
    own_response = await client.get(
        audit_url(organization.id),
        headers=auth_headers(admin.id),
    )
    assert len(own_response.json()) == 1
