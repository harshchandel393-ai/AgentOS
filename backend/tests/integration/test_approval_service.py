import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.approval_service import (
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalNotFoundError,
    create_approval_request,
    review_approval_request,
)


async def create_identity(db_session, organization, role="member"):
    user = User(
        full_name="Approval Tester",
        email=f"approval-{uuid.uuid4().hex[:10]}@example.com",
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


async def create_execution(db_session, organization, requester):
    agent = Agent(
        organization_id=organization.id,
        name=f"Approval Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"Approval Tool {uuid.uuid4().hex[:8]}",
        tool_type="email",
        configuration={},
        created_by=requester.id,
    )
    db_session.add_all([agent, tool])
    await db_session.flush()

    execution = ToolExecution(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=requester.id,
        action="email.send",
        resource="customer/123",
        permission_decision="require_approval",
        permission_reason="Sensitive action",
        status="awaiting_approval",
        input_hash="a" * 64,
    )
    db_session.add(execution)
    await db_session.flush()

    return execution


async def setup_approval(db_session):
    organization = Organization(
        name="Approval Test Organization",
        slug=f"approval-test-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    requester = await create_identity(
        db_session,
        organization,
        role="member",
    )
    reviewer = await create_identity(
        db_session,
        organization,
        role="admin",
    )
    execution = await create_execution(
        db_session,
        organization,
        requester,
    )

    return organization, requester, reviewer, execution


@pytest.mark.asyncio
async def test_create_approval_request_success(db_session):
    organization, requester, _, execution = await setup_approval(db_session)

    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    assert approval.status == "pending"
    assert approval.execution_id == execution.id
    assert approval.organization_id == organization.id
    assert approval.expires_at > datetime.now(UTC)


@pytest.mark.asyncio
async def test_create_duplicate_approval_request_is_rejected(db_session):
    organization, requester, _, execution = await setup_approval(db_session)

    await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    with pytest.raises(ApprovalConflictError):
        await create_approval_request(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            requested_by=requester.id,
        )


@pytest.mark.asyncio
async def test_create_approval_requires_execution_requester(db_session):
    organization, _requester, reviewer, execution = await setup_approval(
        db_session
    )

    with pytest.raises(ApprovalForbiddenError):
        await create_approval_request(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            requested_by=reviewer.id,
        )


@pytest.mark.asyncio
async def test_create_approval_rejects_wrong_execution_state(db_session):
    organization, requester, _, execution = await setup_approval(db_session)
    execution.status = "blocked"
    await db_session.flush()

    with pytest.raises(ApprovalConflictError):
        await create_approval_request(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            requested_by=requester.id,
        )


@pytest.mark.asyncio
async def test_review_approval_success(db_session):
    organization, requester, reviewer, execution = await setup_approval(
        db_session
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    reviewed = await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
        comment="Approved by admin.",
    )

    assert reviewed.status == "approved"
    assert reviewed.reviewed_by == reviewer.id
    assert reviewed.review_comment == "Approved by admin."
    assert reviewed.reviewed_at is not None
    assert execution.status == "awaiting_approval"


@pytest.mark.asyncio
async def test_reject_approval_blocks_execution(db_session):
    organization, requester, reviewer, execution = await setup_approval(
        db_session
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    reviewed = await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="rejected",
    )

    assert reviewed.status == "rejected"
    assert execution.status == "blocked"
    assert execution.error_code == "approval_rejected"


@pytest.mark.asyncio
async def test_requester_cannot_approve_own_request(db_session):
    organization, requester, _, execution = await setup_approval(db_session)
    result = await db_session.execute(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization.id,
            OrganizationMembership.user_id == requester.id,
        )
    )
    requester_membership = result.scalar_one_or_none()

    assert requester_membership is not None

    requester_membership.role = "admin"
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    with pytest.raises(ApprovalForbiddenError):
        await review_approval_request(
            db_session,
            organization_id=organization.id,
            approval_id=approval.id,
            reviewer_id=requester.id,
            decision="approved",
        )


@pytest.mark.asyncio
async def test_member_cannot_review_approval(db_session):
    organization, requester, _, execution = await setup_approval(db_session)
    member = await create_identity(
        db_session,
        organization,
        role="member",
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    with pytest.raises(ApprovalForbiddenError):
        await review_approval_request(
            db_session,
            organization_id=organization.id,
            approval_id=approval.id,
            reviewer_id=member.id,
            decision="approved",
        )


@pytest.mark.asyncio
async def test_expired_approval_blocks_execution(db_session):
    organization, requester, reviewer, execution = await setup_approval(
        db_session
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )
    approval.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.flush()

    reviewed = await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    assert reviewed.status == "expired"
    assert execution.status == "blocked"
    assert execution.error_code == "approval_expired"


@pytest.mark.asyncio
async def test_stale_execution_cannot_be_approved(db_session):
    organization, requester, reviewer, execution = await setup_approval(
        db_session
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )
    execution.status = "failed"
    await db_session.flush()

    with pytest.raises(ApprovalConflictError):
        await review_approval_request(
            db_session,
            organization_id=organization.id,
            approval_id=approval.id,
            reviewer_id=reviewer.id,
            decision="approved",
        )


@pytest.mark.asyncio
async def test_approval_cannot_be_reviewed_twice(db_session):
    organization, requester, reviewer, execution = await setup_approval(
        db_session
    )
    second_reviewer = await create_identity(
        db_session,
        organization,
        role="owner",
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    with pytest.raises(ApprovalConflictError):
        await review_approval_request(
            db_session,
            organization_id=organization.id,
            approval_id=approval.id,
            reviewer_id=second_reviewer.id,
            decision="rejected",
        )


@pytest.mark.asyncio
async def test_review_unknown_approval_returns_not_found(db_session):
    organization, _, reviewer, _ = await setup_approval(db_session)

    with pytest.raises(ApprovalNotFoundError):
        await review_approval_request(
            db_session,
            organization_id=organization.id,
            approval_id=uuid.uuid4(),
            reviewer_id=reviewer.id,
            decision="approved",
        )
