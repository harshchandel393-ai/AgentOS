import uuid

import pytest
from sqlalchemy import select

from app.models.audit_event import AuditEvent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.services.audit_service import record_audit_event


async def create_identity(db_session, *, active=True):
    user = User(
        full_name="Audit Test User",
        email=f"audit-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password="test-hash",
    )
    organization = Organization(
        name="Audit Test Organization",
        slug=f"audit-test-{uuid.uuid4().hex[:10]}",
    )

    db_session.add_all([user, organization])
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role="developer",
        is_active=active,
    )
    db_session.add(membership)
    await db_session.flush()

    return user, organization


@pytest.mark.asyncio
async def test_record_audit_event_persists_event(db_session):
    user, organization = await create_identity(db_session)

    event = await record_audit_event(
        db_session,
        organization_id=organization.id,
        actor_id=user.id,
        event_type="permission.denied",
        target_type="tool",
        target_id="email.send",
        outcome="denied",
        metadata={
            "action": "email.send",
            "permission_decision": "deny",
            "reason_code": "no_matching_grant",
        },
    )

    stored_event = await db_session.scalar(
        select(AuditEvent).where(AuditEvent.id == event.id)
    )

    assert stored_event is not None
    assert stored_event.organization_id == organization.id
    assert stored_event.actor_id == user.id
    assert stored_event.event_type == "permission.denied"
    assert stored_event.target_type == "tool"
    assert stored_event.target_id == "email.send"
    assert stored_event.outcome == "denied"
    assert stored_event.event_metadata["action"] == "email.send"


@pytest.mark.asyncio
async def test_record_audit_event_rejects_inactive_actor(db_session):
    user, organization = await create_identity(
        db_session,
        active=False,
    )

    with pytest.raises(
        PermissionError,
        match="active organization membership",
    ):
        await record_audit_event(
            db_session,
            organization_id=organization.id,
            actor_id=user.id,
            event_type="permission.denied",
            target_type="tool",
            target_id="email.send",
            outcome="denied",
        )


@pytest.mark.asyncio
async def test_record_audit_event_rejects_actor_from_another_organization(
    db_session,
):
    user, _ = await create_identity(db_session)
    _, other_organization = await create_identity(db_session)

    with pytest.raises(
        PermissionError,
        match="active organization membership",
    ):
        await record_audit_event(
            db_session,
            organization_id=other_organization.id,
            actor_id=user.id,
            event_type="permission.denied",
            target_type="tool",
            target_id="email.send",
            outcome="denied",
        )


@pytest.mark.asyncio
async def test_record_audit_event_allows_system_actor(db_session):
    _, organization = await create_identity(db_session)

    event = await record_audit_event(
        db_session,
        organization_id=organization.id,
        actor_id=None,
        event_type="tool_execution.requested",
        target_type="tool_execution",
        target_id="execution-123",
        outcome="pending",
    )

    assert event.id is not None
    assert event.actor_id is None
    assert event.event_metadata == {}
