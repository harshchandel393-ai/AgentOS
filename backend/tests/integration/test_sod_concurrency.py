"""Concurrency test for approval decisions (Blueprint §6.2).

Two authorized decision-makers race to approve the same request while the
requester also attempts to approve it. Exactly one decision may win, and the
requester must always be rejected — concurrency can never bypass separation
of duties. Independent committed fixtures and connections are used so the race
is real, then everything is torn down explicitly.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import hash_password
from app.models.agent import Agent
from app.models.agent_task import AgentTask
from app.models.agent_task_tool_call import AgentTaskToolCall
from app.models.approval_request import ApprovalRequest
from app.models.conversation import Conversation
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.approval_service import (
    ApprovalConflictError,
    ApprovalForbiddenError,
    create_approval_request,
    review_approval_request,
)


@pytest.mark.asyncio
async def test_concurrent_decisions_cannot_bypass_sod(test_engine):
    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_factory() as setup:
        organization = Organization(
            name="SoD Concurrency Organization",
            slug=f"sod-conc-{uuid.uuid4().hex[:10]}",
        )
        setup.add(organization)
        await setup.flush()

        requester = User(
            full_name="SoD Requester",
            email=f"sod-req-{uuid.uuid4().hex[:10]}@example.com",
            hashed_password=hash_password("Test-Password-2026!"),
        )
        admin = User(
            full_name="SoD Admin",
            email=f"sod-admin-{uuid.uuid4().hex[:10]}@example.com",
            hashed_password=hash_password("Test-Password-2026!"),
        )
        approver = User(
            full_name="SoD Approver",
            email=f"sod-approver-{uuid.uuid4().hex[:10]}@example.com",
            hashed_password=hash_password("Test-Password-2026!"),
        )
        setup.add_all([requester, admin, approver])
        await setup.flush()

        setup.add_all(
            [
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=requester.id,
                    role="owner",
                    is_active=True,
                ),
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=admin.id,
                    role="admin",
                    is_active=True,
                ),
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=approver.id,
                    role="approver",
                    is_active=True,
                ),
            ]
        )

        agent = Agent(
            organization_id=organization.id,
            name=f"SoD Conc Agent {uuid.uuid4().hex[:8]}",
            agent_type="custom",
            created_by=requester.id,
        )
        tool = Tool(
            organization_id=organization.id,
            name=f"SoD Conc Tool {uuid.uuid4().hex[:8]}",
            tool_type="email",
            configuration={},
            created_by=requester.id,
        )
        setup.add_all([agent, tool])
        await setup.flush()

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
        setup.add(execution)
        await setup.flush()

        approval = await create_approval_request(
            setup,
            organization_id=organization.id,
            execution_id=execution.id,
            requested_by=requester.id,
        )
        await setup.commit()

        organization_id = organization.id
        approval_id = approval.id
        user_ids = [requester.id, admin.id, approver.id]
        requester_id = requester.id
        admin_id = admin.id
        approver_id = approver.id

    async def decide(user_id):
        async with session_factory() as session:
            try:
                result = await review_approval_request(
                    session,
                    organization_id=organization_id,
                    approval_id=approval_id,
                    reviewer_id=user_id,
                    decision="approved",
                )
                await session.commit()
                return result
            except Exception as exc:  # noqa: BLE001 - returned for assertions
                await session.rollback()
                return exc

    try:
        results = await asyncio.gather(
            decide(admin_id),
            decide(approver_id),
            decide(requester_id),
        )

        successes = [r for r in results if not isinstance(r, Exception)]
        conflicts = [r for r in results if isinstance(r, ApprovalConflictError)]
        forbidden = [r for r in results if isinstance(r, ApprovalForbiddenError)]

        # Exactly one authorized decision wins; the other authorized attempt
        # loses to the single-decision guard; the requester is always denied.
        assert len(successes) == 1
        assert successes[0].status == "approved"
        assert len(conflicts) == 1
        assert len(forbidden) == 1

        # The persisted approval is decided exactly once.
        async with session_factory() as verify:
            persisted = await verify.get(ApprovalRequest, approval_id)
            assert persisted is not None
            assert persisted.status == "approved"
    finally:
        async with session_factory() as cleanup:
            await cleanup.execute(
                text("SET LOCAL agentos.audit_allow_mutation = 'on'")
            )
            await cleanup.execute(
                delete(ApprovalRequest).where(
                    ApprovalRequest.organization_id == organization_id
                )
            )
            await cleanup.execute(
                delete(AgentTaskToolCall).where(
                    AgentTaskToolCall.organization_id == organization_id
                )
            )
            await cleanup.execute(
                delete(AgentTask).where(
                    AgentTask.organization_id == organization_id
                )
            )
            await cleanup.execute(
                delete(Conversation).where(
                    Conversation.organization_id == organization_id
                )
            )
            await cleanup.execute(
                delete(ToolExecution).where(
                    ToolExecution.organization_id == organization_id
                )
            )
            await cleanup.execute(
                delete(Agent).where(Agent.organization_id == organization_id)
            )
            await cleanup.execute(
                delete(Tool).where(Tool.organization_id == organization_id)
            )
            await cleanup.execute(
                delete(OrganizationMembership).where(
                    OrganizationMembership.organization_id == organization_id
                )
            )
            await cleanup.execute(
                delete(User).where(User.id.in_(user_ids))
            )
            await cleanup.execute(
                delete(Organization).where(
                    Organization.id == organization_id
                )
            )
            await cleanup.commit()
