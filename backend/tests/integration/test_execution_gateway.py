import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.core.security import hash_password
from app.models.agent import Agent
from app.models.approval_request import ApprovalRequest
from app.models.audit_event import AuditEvent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.approval_service import (
    review_approval_request,
    revoke_approval_request,
)
from app.services.execution_service import gateway, handlers, resolver
from app.services.execution_service.gateway import (
    ExecutionGatewayConflictError,
    ExecutionGatewayForbiddenError,
    ExecutionGatewayNotFoundError,
    ExecutionGatewayValidationError,
    continue_approved_execution,
    execute_tool_request,
    get_execution,
)
from app.services.execution_service.schemas import ToolExecutionRequest


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    limit: int = 5


@pytest.fixture(autouse=True)
def reset_registry(monkeypatch):
    """Isolate the trusted handler registry between tests."""

    monkeypatch.setattr(handlers, "_HANDLERS", {})
    monkeypatch.setattr(resolver, "TOOL_HANDLER_MAP", {})


def register_handler(call_log, *, result=None, error=None):
    async def handler(arguments):
        call_log.append(arguments)
        if error is not None:
            raise error
        if result is not None:
            return result
        return {"status": "ok"}

    handlers.register_handler("search.handler", handler, SearchArguments)
    resolver.TOOL_HANDLER_MAP["search"] = "search.handler"


async def create_user(db_session, organization, role="developer"):
    user = User(
        full_name="Gateway Tester",
        email=f"gateway-{uuid.uuid4().hex[:10]}@example.com",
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


async def create_organization(db_session):
    organization = Organization(
        name="Gateway Organization",
        slug=f"gateway-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    return organization


async def create_agent(db_session, organization, created_by, status="active"):
    agent = Agent(
        organization_id=organization.id,
        name=f"Gateway Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        status=status,
        created_by=created_by.id,
    )
    db_session.add(agent)
    await db_session.flush()

    return agent


async def create_tool(
    db_session,
    organization,
    created_by,
    tool_type="search",
    status="active",
):
    tool = Tool(
        organization_id=organization.id,
        name=f"Gateway Tool {uuid.uuid4().hex[:8]}",
        tool_type=tool_type,
        configuration={},
        status=status,
        created_by=created_by.id,
    )
    db_session.add(tool)
    await db_session.flush()

    return tool


async def grant_permission(
    db_session,
    organization,
    agent,
    tool,
    created_by,
    *,
    effect="allow",
    action="search",
    resource_pattern="*",
):
    grant = PermissionGrant(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_name=tool.name,
        action=action,
        resource_pattern=resource_pattern,
        effect=effect,
        created_by=created_by.id,
    )
    db_session.add(grant)
    await db_session.flush()

    return grant


async def setup_context(db_session, *, effect="allow"):
    organization = await create_organization(db_session)
    requester = await create_user(db_session, organization, role="developer")
    agent = await create_agent(db_session, organization, requester)
    tool = await create_tool(db_session, organization, requester)
    await grant_permission(
        db_session,
        organization,
        agent,
        tool,
        requester,
        effect=effect,
    )

    return organization, requester, agent, tool


def make_payload(agent, tool, **overrides):
    payload = {
        "agent_id": agent.id,
        "tool_id": tool.id,
        "action": "search",
        "resource": "public-web",
        "arguments": {"query": "agentos"},
    }
    payload.update(overrides)
    return ToolExecutionRequest(**payload)


# ---------------------------------------------------------------------------
# ALLOW path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_allow_execution_invokes_handler_and_succeeds(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "succeeded"
    assert execution.permission_decision == "allow"
    assert execution.started_at is not None
    assert execution.completed_at is not None
    assert execution.result_metadata == {
        "result_type": "object",
        "result_field_count": 1,
    }
    # The handler received the validated arguments only.
    assert call_log == [{"query": "agentos", "limit": 5}]


@pytest.mark.asyncio
async def test_allow_execution_records_lifecycle_audit_events(db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    events = (
        await db_session.scalars(
            select(AuditEvent).where(
                AuditEvent.target_id == str(execution.id)
            )
        )
    ).all()
    event_types = {event.event_type for event in events}

    assert "tool_execution.requested" in event_types
    assert "tool_execution.started" in event_types
    assert "tool_execution.succeeded" in event_types

    # Raw arguments must never be persisted into audit metadata.
    for event in events:
        assert "arguments" not in event.event_metadata
        assert "query" not in event.event_metadata
        assert "result" not in event.event_metadata


# ---------------------------------------------------------------------------
# DENY path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deny_execution_blocks_without_invoking_handler(db_session):
    call_log = []
    register_handler(call_log)

    organization = await create_organization(db_session)
    requester = await create_user(db_session, organization, role="developer")
    agent = await create_agent(db_session, organization, requester)
    tool = await create_tool(db_session, organization, requester)
    # No grant is created: the permission evaluator must return DENY.

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "blocked"
    assert execution.permission_decision == "deny"
    assert execution.completed_at is not None
    assert call_log == []


# ---------------------------------------------------------------------------
# REQUIRE_APPROVAL path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_require_approval_creates_approval_without_handler(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "awaiting_approval"
    assert execution.permission_decision == "require_approval"
    assert call_log == []

    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == execution.id
        )
    )
    assert approval is not None
    assert approval.status == "pending"


# ---------------------------------------------------------------------------
# Handler resolution / validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unknown_tool_type_fails_safely(db_session):
    organization, requester, agent, tool = await setup_context(db_session)
    tool.tool_type = "unmapped-tool-type"
    await db_session.flush()

    with pytest.raises(ExecutionGatewayValidationError):
        await execute_tool_request(
            db_session,
            organization_id=organization.id,
            requested_by=requester.id,
            payload=make_payload(agent, tool),
        )


@pytest.mark.asyncio
async def test_invalid_handler_arguments_are_rejected(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)

    with pytest.raises(ExecutionGatewayValidationError):
        await execute_tool_request(
            db_session,
            organization_id=organization.id,
            requested_by=requester.id,
            payload=make_payload(
                agent,
                tool,
                arguments={"unexpected": "value"},
            ),
        )

    assert call_log == []


@pytest.mark.asyncio
async def test_invalid_tool_and_agent_resources_are_rejected(db_session):
    register_handler([])

    organization, requester, agent, _tool = await setup_context(db_session)
    tool = await create_tool(db_session, organization, requester)
    tool.status = "disabled"
    await db_session.flush()

    from app.services.execution_service.resources import (
        ExecutionResourceConflictError,
    )

    with pytest.raises(ExecutionResourceConflictError):
        await execute_tool_request(
            db_session,
            organization_id=organization.id,
            requested_by=requester.id,
            payload=make_payload(agent, tool),
        )


# ---------------------------------------------------------------------------
# Handler failure and output validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_handler_exception_marks_execution_failed(db_session):
    register_handler([], error=RuntimeError("boom"))

    organization, requester, agent, tool = await setup_context(db_session)

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "failed"
    assert execution.error_code == "handler_execution_failed"
    # Internal exception details must never leak into the record.
    assert "boom" not in (execution.error_message or "")


@pytest.mark.asyncio
async def test_non_object_handler_output_marks_execution_failed(db_session):
    register_handler([], result=["not", "an", "object"])

    organization, requester, agent, tool = await setup_context(db_session)

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "failed"
    assert execution.error_code == "handler_execution_failed"


@pytest.mark.asyncio
async def test_non_finite_handler_output_marks_execution_failed(db_session):
    register_handler([], result={"value": float("nan")})

    organization, requester, agent, tool = await setup_context(db_session)

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "failed"
    assert execution.error_code == "handler_execution_failed"


@pytest.mark.asyncio
async def test_oversized_handler_output_marks_execution_failed(db_session):
    register_handler([], result={"payload": "x" * 70_000})

    organization, requester, agent, tool = await setup_context(db_session)

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "failed"
    assert execution.error_code == "handler_execution_failed"


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_idempotent_allow_request_returns_existing_execution(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    payload = make_payload(agent, tool, idempotency_key="req-1")

    first = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=payload,
    )
    second = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=payload,
    )

    assert first.id == second.id
    assert second.status == "succeeded"
    # The handler must run exactly once.
    assert len(call_log) == 1


@pytest.mark.asyncio
async def test_idempotency_key_conflict_for_different_request(db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)

    await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool, idempotency_key="req-2"),
    )

    with pytest.raises(ExecutionGatewayConflictError):
        await execute_tool_request(
            db_session,
            organization_id=organization.id,
            requested_by=requester.id,
            payload=make_payload(
                agent,
                tool,
                idempotency_key="req-2",
                arguments={"query": "different"},
            ),
        )


@pytest.mark.asyncio
async def test_idempotent_approval_request_is_not_duplicated(db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )
    payload = make_payload(agent, tool, idempotency_key="req-3")

    first = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=payload,
    )
    second = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=payload,
    )

    assert first.id == second.id
    approvals = (
        await db_session.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.execution_id == first.id
            )
        )
    ).all()
    assert len(approvals) == 1


# ---------------------------------------------------------------------------
# Atomic claiming
# ---------------------------------------------------------------------------


async def create_pending_execution(db_session, organization, agent, tool, user):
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
    db_session.add(execution)
    await db_session.flush()

    return execution


@pytest.mark.asyncio
async def test_claim_execution_allows_only_one_worker(db_session):
    organization, requester, agent, tool = await setup_context(db_session)
    execution = await create_pending_execution(
        db_session, organization, agent, tool, requester
    )

    first_claim = await gateway.claim_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
    )
    second_claim = await gateway.claim_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
    )

    assert first_claim is True
    assert second_claim is False

    await db_session.refresh(execution)
    assert execution.status == "running"


@pytest.mark.asyncio
async def test_claim_conflict_never_invokes_handler(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    execution = await create_pending_execution(
        db_session, organization, agent, tool, requester
    )

    # Simulate another worker having already claimed the execution.
    assert await gateway.claim_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
    )

    registration = resolver.resolve_tool_handler(tool)

    result = await gateway._claim_and_run(
        db_session,
        organization_id=organization.id,
        actor_id=requester.id,
        execution_id=execution.id,
        from_status="pending",
        registration=registration,
        arguments={"query": "agentos"},
    )

    assert result.status == "running"
    assert call_log == []


# ---------------------------------------------------------------------------
# Approval-aware continuation
# ---------------------------------------------------------------------------


async def setup_approved_execution(db_session):
    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )
    reviewer = await create_user(db_session, organization, role="admin")

    payload = make_payload(agent, tool)
    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=payload,
    )

    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == execution.id
        )
    )

    return organization, requester, reviewer, agent, tool, execution, approval


@pytest.mark.asyncio
async def test_approved_execution_continuation_runs_handler(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    result = await continue_approved_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        actor_id=requester.id,
        arguments={"query": "agentos"},
    )

    assert result.status == "succeeded"
    assert call_log == [{"query": "agentos", "limit": 5}]

    events = (
        await db_session.scalars(
            select(AuditEvent).where(
                AuditEvent.target_id == str(execution.id)
            )
        )
    ).all()
    event_types = {event.event_type for event in events}
    assert "tool_execution.approval_continued" in event_types
    assert "tool_execution.succeeded" in event_types


@pytest.mark.asyncio
async def test_pending_approval_cannot_be_continued(db_session):
    register_handler([])

    (
        organization,
        requester,
        _reviewer,
        _agent,
        _tool,
        execution,
        _approval,
    ) = await setup_approved_execution(db_session)

    with pytest.raises(ExecutionGatewayConflictError):
        await continue_approved_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            actor_id=requester.id,
            arguments={"query": "agentos"},
        )


@pytest.mark.asyncio
async def test_rejected_approval_cannot_be_continued(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="rejected",
    )

    with pytest.raises(ExecutionGatewayConflictError):
        await continue_approved_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            actor_id=requester.id,
            arguments={"query": "agentos"},
        )

    assert call_log == []


@pytest.mark.asyncio
async def test_expired_approved_execution_is_blocked(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        _reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    # Approval was granted but has since expired.
    approval.status = "approved"
    approval.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.flush()

    result = await continue_approved_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        actor_id=requester.id,
        arguments={"query": "agentos"},
    )

    assert result.status == "blocked"
    assert result.error_code == "approval_expired"
    assert approval.status == "expired"
    assert call_log == []


@pytest.mark.asyncio
async def test_continuation_re_evaluates_and_blocks_on_deny(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    # Permission is tightened to DENY before the execution continues.
    grant = await db_session.scalar(
        select(PermissionGrant).where(
            PermissionGrant.organization_id == organization.id
        )
    )
    grant.effect = "deny"
    await db_session.flush()

    result = await continue_approved_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        actor_id=requester.id,
        arguments={"query": "agentos"},
    )

    assert result.status == "blocked"
    assert result.error_code == "permission_denied"
    assert call_log == []


@pytest.mark.asyncio
async def test_continuation_rejects_mismatched_arguments(db_session):
    register_handler([])

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    with pytest.raises(ExecutionGatewayConflictError):
        await continue_approved_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            actor_id=requester.id,
            arguments={"query": "tampered"},
        )


@pytest.mark.asyncio
async def test_continuation_requires_active_membership(db_session):
    register_handler([])

    (
        organization,
        _requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    outsider = await create_user(db_session, organization, role="developer")
    await db_session.execute(
        OrganizationMembership.__table__.update()
        .where(OrganizationMembership.user_id == outsider.id)
        .values(is_active=False)
    )
    await db_session.flush()

    with pytest.raises(ExecutionGatewayForbiddenError):
        await continue_approved_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            actor_id=outsider.id,
            arguments={"query": "agentos"},
        )


@pytest.mark.asyncio
async def test_approved_execution_cannot_be_continued_twice(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    first = await continue_approved_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        actor_id=requester.id,
        arguments={"query": "agentos"},
    )
    assert first.status == "succeeded"

    # A second continuation must never re-run the handler.
    with pytest.raises(ExecutionGatewayConflictError):
        await continue_approved_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            actor_id=requester.id,
            arguments={"query": "agentos"},
        )

    assert len(call_log) == 1


@pytest.mark.asyncio
async def test_approved_execution_consumes_approval(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    result = await continue_approved_execution(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        actor_id=requester.id,
        arguments={"query": "agentos"},
    )

    assert result.status == "succeeded"

    refreshed = await db_session.scalar(
        select(ApprovalRequest)
        .where(ApprovalRequest.id == approval.id)
        .execution_options(populate_existing=True)
    )
    assert refreshed is not None
    assert refreshed.status == "consumed"
    assert refreshed.consumed_at is not None


@pytest.mark.asyncio
async def test_revoked_approval_cannot_be_continued(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )
    await revoke_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        actor_id=reviewer.id,
    )

    with pytest.raises(ExecutionGatewayConflictError):
        await continue_approved_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            actor_id=requester.id,
            arguments={"query": "agentos"},
        )

    assert call_log == []


@pytest.mark.asyncio
async def test_continuation_rejects_mismatched_approval_hash(db_session):
    call_log = []
    register_handler(call_log)

    (
        organization,
        requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    # Tampering with the stored argument fingerprint must stop execution.
    approval.args_hash = "0" * 64
    await db_session.flush()

    with pytest.raises(ExecutionGatewayConflictError):
        await continue_approved_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
            actor_id=requester.id,
            arguments={"query": "agentos"},
        )

    assert call_log == []


@pytest.mark.asyncio
async def test_continuation_is_organization_scoped(db_session):
    register_handler([])

    (
        organization,
        _requester,
        reviewer,
        _agent,
        _tool,
        execution,
        approval,
    ) = await setup_approved_execution(db_session)

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    # An execution from a different organization must never be resumable.
    other_organization = await create_organization(db_session)
    other_member = await create_user(
        db_session, other_organization, role="developer"
    )

    with pytest.raises(ExecutionGatewayNotFoundError):
        await continue_approved_execution(
            db_session,
            organization_id=other_organization.id,
            execution_id=execution.id,
            actor_id=other_member.id,
            arguments={"query": "agentos"},
        )


@pytest.mark.asyncio
async def test_get_execution_is_organization_scoped(db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    other_organization = await create_organization(db_session)

    assert (
        await get_execution(
            db_session,
            organization_id=other_organization.id,
            execution_id=execution.id,
        )
        is None
    )
    assert (
        await get_execution(
            db_session,
            organization_id=organization.id,
            execution_id=execution.id,
        )
        is not None
    )


# ---------------------------------------------------------------------------
# Handler timeout
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_handler_timeout_marks_execution_failed(db_session, monkeypatch):
    monkeypatch.setattr(gateway, "HANDLER_TIMEOUT_SECONDS", 0.05)
    call_log = []

    async def slow_handler(arguments):
        call_log.append(arguments)
        await asyncio.sleep(5)
        return {"status": "ok"}

    handlers.register_handler("search.handler", slow_handler, SearchArguments)
    resolver.TOOL_HANDLER_MAP["search"] = "search.handler"

    organization, requester, agent, tool = await setup_context(db_session)

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    # The handler is cancelled and the execution is finalized as failed.
    assert execution.status == "failed"
    assert execution.error_code == "handler_timeout"
    assert execution.completed_at is not None
    assert call_log == [{"query": "agentos", "limit": 5}]


# ---------------------------------------------------------------------------
# Stale execution recovery
# ---------------------------------------------------------------------------


async def create_running_execution(
    db_session, organization, agent, tool, user, *, started_at
):
    execution = ToolExecution(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=user.id,
        action="search",
        resource="public-web",
        permission_decision="allow",
        permission_reason="grant",
        status="running",
        input_hash="a" * 64,
        started_at=started_at,
    )
    db_session.add(execution)
    await db_session.flush()

    return execution


@pytest.mark.asyncio
async def test_stale_running_execution_is_recovered(db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    execution = await create_running_execution(
        db_session,
        organization,
        agent,
        tool,
        requester,
        started_at=datetime.now(UTC) - timedelta(hours=1),
    )

    recovered = await gateway.recover_stale_executions(
        db_session,
        organization_id=organization.id,
        actor_id=requester.id,
        older_than_seconds=60,
    )

    assert [item.id for item in recovered] == [execution.id]
    assert execution.status == "failed"
    assert execution.error_code == "execution_timeout"
    assert execution.completed_at is not None

    events = (
        await db_session.scalars(
            select(AuditEvent).where(
                AuditEvent.target_id == str(execution.id)
            )
        )
    ).all()
    assert "tool_execution.failed" in {event.event_type for event in events}


@pytest.mark.asyncio
async def test_recent_running_execution_is_not_recovered(db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    execution = await create_running_execution(
        db_session,
        organization,
        agent,
        tool,
        requester,
        started_at=datetime.now(UTC),
    )

    recovered = await gateway.recover_stale_executions(
        db_session,
        organization_id=organization.id,
        actor_id=requester.id,
        older_than_seconds=60,
    )

    assert recovered == []
    assert execution.status == "running"


@pytest.mark.asyncio
async def test_recovery_rejects_out_of_range_timeout(db_session):
    register_handler([])

    organization, requester, _agent, _tool = await setup_context(db_session)

    with pytest.raises(ValueError):
        await gateway.recover_stale_executions(
            db_session,
            organization_id=organization.id,
            actor_id=requester.id,
            older_than_seconds=5,
        )


# ---------------------------------------------------------------------------
# Blueprint §8.2: input_schema, risk and enabled enforcement in the gateway
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_input_schema_violation_is_rejected_before_handler(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    tool.input_schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    }
    await db_session.flush()

    with pytest.raises(ExecutionGatewayValidationError):
        await execute_tool_request(
            db_session,
            organization_id=organization.id,
            requested_by=requester.id,
            payload=make_payload(
                agent,
                tool,
                arguments={"unexpected": "value"},
            ),
        )

    assert call_log == []


@pytest.mark.asyncio
async def test_valid_arguments_pass_input_schema(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    tool.input_schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    }
    await db_session.flush()

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool, arguments={"query": "agentos"}),
    )

    assert execution.status == "succeeded"
    assert call_log == [{"query": "agentos", "limit": 5}]


@pytest.mark.asyncio
async def test_disabled_tool_is_blocked_before_adapter(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    tool.status = "disabled"
    await db_session.flush()

    from app.services.execution_service.resources import (
        ExecutionResourceConflictError,
    )

    with pytest.raises(ExecutionResourceConflictError):
        await execute_tool_request(
            db_session,
            organization_id=organization.id,
            requested_by=requester.id,
            payload=make_payload(agent, tool),
        )

    assert call_log == []


@pytest.mark.asyncio
async def test_high_risk_tool_requires_approval(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    tool.risk = "high"
    await db_session.flush()

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "awaiting_approval"
    assert execution.permission_decision == "require_approval"
    assert call_log == []


@pytest.mark.asyncio
async def test_low_risk_tool_still_allows_execution(db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    tool.risk = "low"
    await db_session.flush()

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "succeeded"
    assert execution.permission_decision == "allow"
    assert len(call_log) == 1


@pytest.mark.asyncio
async def test_denied_risk_tool_is_never_relaxed(db_session):
    call_log = []
    register_handler(call_log)

    # No grant is created: the evaluator returns DENY, and the high-risk
    # escalation must never relax a DENY into an approval.
    organization = await create_organization(db_session)
    requester = await create_user(db_session, organization, role="developer")
    agent = await create_agent(db_session, organization, requester)
    tool = await create_tool(db_session, organization, requester)
    tool.risk = "critical"
    await db_session.flush()

    execution = await execute_tool_request(
        db_session,
        organization_id=organization.id,
        requested_by=requester.id,
        payload=make_payload(agent, tool),
    )

    assert execution.status == "blocked"
    assert execution.permission_decision == "deny"
    assert call_log == []
