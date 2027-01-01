import uuid

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from app.models.audit_event import AuditEvent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.services.audit_service import (
    record_audit_event,
    verify_audit_chain,
)

ALLOW_MUTATION_SQL = text(
    "SELECT set_config('agentos.audit_allow_mutation', 'on', false)"
)


async def create_organization(db_session) -> Organization:
    organization = Organization(
        name="Audit Chain Organization",
        slug=f"audit-chain-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    return organization


async def create_active_member(db_session, organization) -> User:
    user = User(
        full_name="Audit Chain User",
        email=f"audit-chain-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password="test-hash",
    )
    db_session.add(user)
    await db_session.flush()

    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="developer",
            is_active=True,
        )
    )
    await db_session.flush()

    return user


async def record_events(
    db_session,
    organization_id,
    actor_id,
    count: int,
) -> list[AuditEvent]:
    events = []
    for index in range(count):
        events.append(
            await record_audit_event(
                db_session,
                organization_id=organization_id,
                actor_id=actor_id,
                event_type="permission.denied",
                target_type="tool",
                target_id=f"tool-{index}",
                outcome="denied",
                metadata={"action": "email.send", "duration_ms": index},
            )
        )
    return events


async def create_chain(db_session, count: int):
    """Create an organization with an actor and ``count`` chained events.

    Returns the organization id, actor id and the recorded events. Ids are
    plain values so tests can expire the session without triggering lazy loads.
    """

    organization = await create_organization(db_session)
    actor = await create_active_member(db_session, organization)
    organization_id = organization.id
    actor_id = actor.id

    events = await record_events(
        db_session, organization_id, actor_id, count
    )

    return organization_id, actor_id, events


@pytest.mark.asyncio
async def test_events_form_a_linked_chain(db_session):
    _, _, events = await create_chain(db_session, 3)
    first, second, third = events

    assert first.chain_sequence == 0
    assert second.chain_sequence == 1
    assert third.chain_sequence == 2

    assert first.prev_hash is None
    assert second.prev_hash == first.hash
    assert third.prev_hash == second.hash

    for event in events:
        assert event.hash is not None
        assert len(event.hash) == 64
        assert event.hash != event.prev_hash


@pytest.mark.asyncio
async def test_verify_audit_chain_passes_for_intact_chain(db_session):
    organization_id, _, events = await create_chain(db_session, 3)

    verification = await verify_audit_chain(
        db_session, organization_id=organization_id
    )

    assert verification.ok is True
    assert verification.checked == 3
    assert verification.head_hash == events[-1].hash
    assert verification.broken_at is None
    assert verification.reason is None


@pytest.mark.asyncio
async def test_chains_are_independent_per_organization(db_session):
    first_org_id, _, _ = await create_chain(db_session, 2)
    second_org_id, _, second_events = await create_chain(db_session, 2)

    # Each organization's chain starts at zero regardless of the other.
    assert second_events[0].chain_sequence == 0
    assert second_events[0].prev_hash is None

    for organization_id in (first_org_id, second_org_id):
        verification = await verify_audit_chain(
            db_session, organization_id=organization_id
        )
        assert verification.ok is True
        assert verification.checked == 2


@pytest.mark.asyncio
async def test_tampering_with_content_is_detected(db_session):
    organization_id, _, events = await create_chain(db_session, 2)
    first_id = events[0].id

    # Opt in as a privileged actor to simulate tampering past the trigger.
    await db_session.execute(ALLOW_MUTATION_SQL)
    await db_session.execute(
        update(AuditEvent)
        .where(AuditEvent.id == first_id)
        .values(outcome="failure")
    )
    db_session.expire_all()

    verification = await verify_audit_chain(
        db_session, organization_id=organization_id
    )

    assert verification.ok is False
    assert verification.reason == "hash_mismatch"
    assert verification.broken_at == first_id
    assert verification.checked == 0


@pytest.mark.asyncio
async def test_tampering_with_linkage_is_detected(db_session):
    organization_id, _, events = await create_chain(db_session, 2)
    first_hash = events[0].hash
    second_id = events[1].id

    await db_session.execute(ALLOW_MUTATION_SQL)
    await db_session.execute(
        update(AuditEvent)
        .where(AuditEvent.id == second_id)
        .values(prev_hash="0" * 64)
    )
    db_session.expire_all()

    verification = await verify_audit_chain(
        db_session, organization_id=organization_id
    )

    assert verification.ok is False
    assert verification.reason == "prev_hash_mismatch"
    assert verification.broken_at == second_id
    assert verification.checked == 1
    assert verification.head_hash == first_hash


@pytest.mark.asyncio
async def test_removed_event_is_detected(db_session):
    organization_id, _, events = await create_chain(db_session, 3)
    second_id = events[1].id
    third_id = events[2].id

    await db_session.execute(ALLOW_MUTATION_SQL)
    await db_session.execute(
        delete(AuditEvent).where(AuditEvent.id == second_id)
    )
    db_session.expire_all()

    verification = await verify_audit_chain(
        db_session, organization_id=organization_id
    )

    assert verification.ok is False
    assert verification.reason == "sequence_gap"
    assert verification.broken_at == third_id
    assert verification.checked == 1


@pytest.mark.asyncio
async def test_update_is_rejected_by_immutability_trigger(db_session):
    _, _, events = await create_chain(db_session, 1)
    first_id = events[0].id

    with pytest.raises(DBAPIError, match="append-only"):
        await db_session.execute(
            update(AuditEvent)
            .where(AuditEvent.id == first_id)
            .values(outcome="failure")
        )


@pytest.mark.asyncio
async def test_delete_is_rejected_by_immutability_trigger(db_session):
    _, _, events = await create_chain(db_session, 1)
    first_id = events[0].id

    with pytest.raises(DBAPIError, match="append-only"):
        await db_session.execute(
            delete(AuditEvent).where(AuditEvent.id == first_id)
        )


@pytest.mark.asyncio
async def test_chain_head_is_the_latest_event(db_session):
    organization_id, _, _ = await create_chain(db_session, 4)

    latest = await db_session.scalar(
        select(AuditEvent)
        .where(AuditEvent.organization_id == organization_id)
        .order_by(AuditEvent.chain_sequence.desc())
        .limit(1)
    )

    verification = await verify_audit_chain(
        db_session, organization_id=organization_id
    )

    assert latest is not None
    assert verification.ok is True
    assert verification.head_hash == latest.hash
