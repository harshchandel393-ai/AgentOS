import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.services.audit_service import record_audit_event


async def create_identity(db_session, organization, role="viewer"):
    user = User(
        full_name=f"Security Tester {role}",
        email=f"security-{role}-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role=role,
        is_active=True,
    )
    db_session.add(membership)
    await db_session.flush()

    return user


async def setup_org(db_session):
    organization = Organization(
        name="Security Center Org",
        slug=f"security-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    owner = await create_identity(db_session, organization, role="owner")
    member = await create_identity(db_session, organization, role="viewer")

    return organization, owner, member


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def security_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/security/events"


@pytest.mark.asyncio
async def test_security_events_returns_only_security_types(
    client, db_session
):
    organization, owner, _member = await setup_org(db_session)

    await record_audit_event(
        db_session,
        organization_id=organization.id,
        actor_id=owner.id,
        event_type="tool_execution.blocked",
        target_type="tool_execution",
        target_id=str(uuid.uuid4()),
        outcome="denied",
        metadata={"reason_code": "permission_denied"},
    )
    await record_audit_event(
        db_session,
        organization_id=organization.id,
        actor_id=owner.id,
        event_type="conversation.created",
        target_type="conversation",
        target_id=str(uuid.uuid4()),
        outcome="success",
    )

    response = await client.get(
        security_url(organization.id),
        headers=auth_headers(owner.id),
    )

    assert response.status_code == 200
    events = response.json()
    assert len(events) == 1
    assert events[0]["event_type"] == "tool_execution.blocked"
    assert events[0]["outcome"] == "denied"


@pytest.mark.asyncio
async def test_security_events_require_admin(client, db_session):
    organization, _owner, member = await setup_org(db_session)

    response = await client.get(
        security_url(organization.id),
        headers=auth_headers(member.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_security_events_filter_by_supported_type(
    client, db_session
):
    organization, owner, _member = await setup_org(db_session)

    await record_audit_event(
        db_session,
        organization_id=organization.id,
        actor_id=owner.id,
        event_type="membership.role_changed",
        target_type="organization_membership",
        target_id=str(uuid.uuid4()),
        outcome="success",
        metadata={"role": "admin"},
    )

    response = await client.get(
        security_url(organization.id),
        params={"event_type": "approval.approved"},
        headers=auth_headers(owner.id),
    )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_security_events_reject_non_security_filter(
    client, db_session
):
    organization, owner, _member = await setup_org(db_session)

    response = await client.get(
        security_url(organization.id),
        params={"event_type": "conversation.created"},
        headers=auth_headers(owner.id),
    )

    assert response.status_code == 422
