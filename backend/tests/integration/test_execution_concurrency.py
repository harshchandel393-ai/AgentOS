import asyncio
import uuid

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.schemas.executions import ToolExecutionRequest
from app.services.execution_service import gateway, handlers, resolver


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    limit: int = 5


async def _create_committed_fixtures(session: AsyncSession):
    """Create and commit fixtures visible to independent connections."""

    organization = Organization(
        name="Concurrency Organization",
        slug=f"concurrency-{uuid.uuid4().hex[:10]}",
    )
    session.add(organization)
    await session.flush()

    user = User(
        full_name="Concurrency Tester",
        email=f"concurrency-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    session.add(user)
    await session.flush()

    session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="developer",
            is_active=True,
        )
    )

    agent = Agent(
        organization_id=organization.id,
        name=f"Concurrency Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=user.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"Concurrency Tool {uuid.uuid4().hex[:8]}",
        tool_type="search",
        configuration={},
        created_by=user.id,
    )
    session.add_all([agent, tool])
    await session.flush()

    execution = ToolExecution(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=user.id,
        action="search",
        resource="public-web",
        permission_decision="allow",
        permission_reason="grant",
        status="pending",
        input_hash="a" * 64,
    )
    session.add(execution)
    await session.flush()

    await session.commit()

    return organization, user, agent, tool, execution


async def _cleanup(session: AsyncSession, ids: dict):
    # The audit log is append-only (a DB trigger rejects UPDATE/DELETE). This
    # test commits real rows, so it must opt out explicitly to tear them down.
    await session.execute(
        text("SET LOCAL agentos.audit_allow_mutation = 'on'")
    )
    await session.execute(
        delete(ToolExecution).where(
            ToolExecution.organization_id == ids["organization_id"]
        )
    )
    await session.execute(
        delete(PermissionGrant).where(
            PermissionGrant.organization_id == ids["organization_id"]
        )
    )
    await session.execute(
        delete(Agent).where(
            Agent.organization_id == ids["organization_id"]
        )
    )
    await session.execute(
        delete(Tool).where(
            Tool.organization_id == ids["organization_id"]
        )
    )
    await session.execute(
        delete(OrganizationMembership).where(
            OrganizationMembership.organization_id == ids["organization_id"]
        )
    )
    await session.execute(
        delete(User).where(User.id == ids["user_id"])
    )
    await session.execute(
        delete(Organization).where(
            Organization.id == ids["organization_id"]
        )
    )
    await session.commit()


@pytest.mark.asyncio
async def test_concurrent_claims_allow_exactly_one_worker(test_engine):
    """Two independent connections race to claim the same execution.

    Exactly one conditional UPDATE must succeed; the other must observe the
    already ``running`` execution and report a claim conflict.
    """

    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_factory() as setup_session:
        organization, user, _agent, _tool, execution = (
            await _create_committed_fixtures(setup_session)
        )
        ids = {
            "organization_id": organization.id,
            "user_id": user.id,
        }

    try:
        async with (
            session_factory() as first_session,
            session_factory() as second_session,
        ):
            results = await asyncio.gather(
                gateway.claim_execution(
                    first_session,
                    organization_id=organization.id,
                    execution_id=execution.id,
                ),
                gateway.claim_execution(
                    second_session,
                    organization_id=organization.id,
                    execution_id=execution.id,
                ),
            )

        assert sorted(results) == [False, True]

        # Confirm the persisted state is a single ``running`` execution.
        async with session_factory() as verify_session:
            persisted = await verify_session.get(
                ToolExecution, execution.id
            )
            assert persisted is not None
            assert persisted.status == "running"
    finally:
        async with session_factory() as cleanup_session:
            await _cleanup(cleanup_session, ids)


@pytest.mark.asyncio
async def test_concurrent_idempotent_requests_execute_once(test_engine):
    """Two independent connections submit the same idempotency key.

    The unique constraint plus the IntegrityError recovery must collapse the
    race into a single execution with a single handler invocation.
    """

    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_factory() as setup_session:
        organization, user, agent, tool, _execution = (
            await _create_committed_fixtures(setup_session)
        )
        setup_session.add(
            PermissionGrant(
                organization_id=organization.id,
                agent_id=agent.id,
                tool_name=tool.name,
                action="search",
                resource_pattern="*",
                effect="allow",
                created_by=user.id,
            )
        )
        await setup_session.commit()
        ids = {
            "organization_id": organization.id,
            "user_id": user.id,
        }

    call_log = []

    async def handler(arguments):
        call_log.append(arguments)
        return {"status": "ok"}

    handlers.register_handler("concurrency.search", handler, SearchArguments)
    resolver.TOOL_HANDLER_MAP["search"] = "concurrency.search"

    payload = ToolExecutionRequest(
        agent_id=agent.id,
        tool_id=tool.id,
        action="search",
        resource="public-web",
        arguments={"query": "agentos"},
        idempotency_key="race-key-1",
    )

    try:
        async with (
            session_factory() as first_session,
            session_factory() as second_session,
        ):
            first, second = await asyncio.gather(
                gateway.execute_tool_request(
                    first_session,
                    organization_id=organization.id,
                    requested_by=user.id,
                    payload=payload,
                ),
                gateway.execute_tool_request(
                    second_session,
                    organization_id=organization.id,
                    requested_by=user.id,
                    payload=payload,
                ),
            )

        # Both callers must observe the same execution, and the trusted
        # handler must run exactly once.
        assert first.id == second.id
        assert len(call_log) == 1
    finally:
        async with session_factory() as cleanup_session:
            await _cleanup(cleanup_session, ids)
