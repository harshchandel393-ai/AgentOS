"""Integration tests for the agent runtime reasoning loop.

Everything runs against the real backend: the execution gateway, permission
evaluator, approval service, audit service and the trusted-handler registry.
Only the AI provider is a deterministic test double, so no credentials or
network access are required.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.ai import AIProvider, AIResponse, TokenUsage
from app.ai.errors import (
    AIProviderInvalidResponseError,
    AIProviderTimeoutError,
    AIProviderUnavailableError,
)
from app.core.security import hash_password
from app.models.agent import Agent
from app.models.agent_task import AgentTask
from app.models.approval_request import ApprovalRequest
from app.models.audit_event import AuditEvent
from app.models.conversation import Conversation
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.approval_service import review_approval_request
from app.services.execution_service import handlers, resolver
from app.services.runtime_service import (
    ConversationConflictError,
    RuntimeLimits,
    TaskConflictError,
    TaskNotFoundError,
    TaskNotResumableError,
    cancel_task,
    create_conversation,
    get_conversation,
    get_task,
    list_conversations,
    list_messages,
    list_task_tool_calls,
    resume_task,
    submit_task,
)


class EchoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class FakeProvider:
    """A deterministic :class:`AIProvider` for the runtime tests."""

    name = "fake"

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    async def generate(
        self,
        *,
        system_instruction,
        prompt,
        response_schema=None,
        max_output_tokens=None,
    ):
        self.calls.append(
            {
                "system_instruction": system_instruction,
                "prompt": prompt,
                "response_schema": response_schema,
            }
        )

        if not self._responses:
            raise AssertionError("FakeProvider ran out of responses")

        item = self._responses.pop(0)

        if isinstance(item, Exception):
            raise item

        if item is None:
            return AIResponse(
                text="(no structured plan)",
                model="fake-model",
                provider="fake",
                usage=TokenUsage(),
                structured=None,
            )

        return AIResponse(
            text=json.dumps(item),
            model="fake-model",
            provider="fake",
            usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            structured=item,
        )


def assert_provider_protocol(provider):
    assert isinstance(provider, AIProvider)


def final_plan(response="done"):
    return {"type": "final", "response": response}


def tool_plan(tool, **arguments):
    return {"type": "tool_call", "tool": tool, "arguments": arguments}


@pytest.fixture(autouse=True)
def isolate_registry(monkeypatch):
    """Give each test its own copy of the handler registry."""

    monkeypatch.setattr(handlers, "_HANDLERS", dict(handlers._HANDLERS))
    monkeypatch.setattr(
        resolver, "TOOL_HANDLER_MAP", dict(resolver.TOOL_HANDLER_MAP)
    )


def register_broken_handler():
    async def handler(arguments):
        raise RuntimeError("boom")

    handlers.register_handler("runtime.broken", handler, EchoArguments)
    resolver.TOOL_HANDLER_MAP["broken"] = "runtime.broken"


async def create_user(db, organization, role="developer"):
    user = User(
        full_name="Runtime Tester",
        email=f"runtime-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db.add(user)
    await db.flush()

    db.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=role,
            is_active=True,
        )
    )
    await db.flush()
    return user


async def create_organization(db):
    organization = Organization(
        name="Runtime Organization",
        slug=f"runtime-{uuid.uuid4().hex[:10]}",
    )
    db.add(organization)
    await db.flush()
    return organization


async def create_agent(db, organization, created_by, status="active"):
    agent = Agent(
        organization_id=organization.id,
        name=f"Runtime Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        status=status,
        created_by=created_by.id,
    )
    db.add(agent)
    await db.flush()
    return agent


async def create_conversation_row(db, organization, agent, created_by):
    conversation = Conversation(
        organization_id=organization.id,
        agent_id=agent.id,
        created_by=created_by.id,
        status="active",
    )
    db.add(conversation)
    await db.flush()
    return conversation


async def create_tool(
    db,
    organization,
    created_by,
    *,
    name="calculator",
    tool_type="calculator",
    status="active",
):
    tool = Tool(
        organization_id=organization.id,
        name=name,
        tool_type=tool_type,
        configuration={},
        status=status,
        created_by=created_by.id,
    )
    db.add(tool)
    await db.flush()
    return tool


async def grant_execute(db, organization, agent, tool, created_by, effect="allow"):
    db.add(
        PermissionGrant(
            organization_id=organization.id,
            agent_id=agent.id,
            tool_name=tool.name,
            action="execute",
            resource_pattern="*",
            effect=effect,
            created_by=created_by.id,
        )
    )
    await db.flush()


async def setup(db, *, effect=None, with_tool=True):
    organization = await create_organization(db)
    requester = await create_user(db, organization)
    agent = await create_agent(db, organization, requester)
    conversation = await create_conversation_row(db, organization, agent, requester)

    tool = None
    if with_tool:
        tool = await create_tool(db, organization, requester)
        if effect is not None:
            await grant_execute(db, organization, agent, tool, requester, effect)

    return organization, requester, agent, conversation, tool


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_direct_final_answer_succeeds(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([final_plan("Hello from the agent")])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Say hello",
        provider=provider,
    )

    assert task.status == "succeeded"
    assert task.final_response == "Hello from the agent"
    assert task.iteration_count == 1

    messages = await list_messages(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
    )
    roles = sorted(message.role for message in messages)
    assert roles == ["assistant", "user"]


@pytest.mark.asyncio
async def test_tool_call_is_executed_through_the_gateway(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [tool_plan(tool.name, expression="2 + 2"), final_plan("Four")]
    )
    assert_provider_protocol(provider)

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="What is 2 + 2?",
        provider=provider,
    )

    assert task.status == "succeeded"
    assert task.final_response == "Four"
    assert task.tool_call_count == 1
    assert task.plan == [
        {"step": 1, "tool": tool.name, "status": "succeeded"},
    ]

    tool_calls = await list_task_tool_calls(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
    )
    assert len(tool_calls) == 1
    assert tool_calls[0].status == "succeeded"
    assert tool_calls[0].execution_id is not None

    execution = await db_session.scalar(
        select(ToolExecution).where(ToolExecution.id == tool_calls[0].execution_id)
    )
    assert execution.status == "succeeded"
    assert execution.permission_decision == "allow"


@pytest.mark.asyncio
async def test_model_receives_bounded_conversation_context(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([final_plan("ok")])

    await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Remember this",
        provider=provider,
    )

    prompt = provider.calls[0]["prompt"]
    assert "Remember this" in prompt
    assert provider.calls[0]["response_schema"].__name__ == "AgentPlan"


# ---------------------------------------------------------------------------
# Tool selection and schema validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unknown_tool_is_reported_and_not_executed(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [tool_plan("does-not-exist", x=1), final_plan("recovered")]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Use a tool",
        provider=provider,
    )

    assert task.status == "succeeded"
    assert task.plan == [
        {"step": 1, "tool": "does-not-exist", "status": "failed"},
    ]
    executions = (await db_session.scalars(select(ToolExecution))).all()
    assert executions == []


@pytest.mark.asyncio
async def test_invalid_tool_arguments_fail_schema_validation(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [tool_plan(tool.name, not_expression=1), final_plan("recovered")]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Bad args",
        provider=provider,
    )

    assert task.status == "succeeded"
    assert task.plan[0]["status"] == "failed"

    tool_calls = await list_task_tool_calls(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
    )
    # Schema validation rejects the call before any execution row is created.
    assert tool_calls == []


# ---------------------------------------------------------------------------
# Permission enforcement
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_denied_tool_is_blocked_and_never_executed(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="deny"
    )
    provider = FakeProvider(
        [tool_plan(tool.name, expression="1 + 1"), final_plan("denied")]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Try a denied tool",
        provider=provider,
    )

    assert task.status == "succeeded"
    assert task.plan[0]["status"] == "denied"

    tool_calls = await list_task_tool_calls(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
    )
    assert tool_calls[0].status == "denied"

    execution = await db_session.scalar(
        select(ToolExecution).where(ToolExecution.id == tool_calls[0].execution_id)
    )
    assert execution.status == "blocked"
    assert execution.permission_decision == "deny"


@pytest.mark.asyncio
async def test_missing_grant_defaults_to_deny(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect=None
    )
    provider = FakeProvider(
        [tool_plan(tool.name, expression="1 + 1"), final_plan("blocked")]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="No grant",
        provider=provider,
    )

    tool_calls = await list_task_tool_calls(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
    )
    assert tool_calls[0].status == "denied"


# ---------------------------------------------------------------------------
# Tool execution failure
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_handler_failure_is_reported_and_loop_continues(db_session):
    register_broken_handler()

    organization = await create_organization(db_session)
    requester = await create_user(db_session, organization)
    agent = await create_agent(db_session, organization, requester)
    conversation = await create_conversation_row(
        db_session, organization, agent, requester
    )
    tool = await create_tool(
        db_session,
        organization,
        requester,
        name="broken",
        tool_type="broken",
    )
    await grant_execute(db_session, organization, agent, tool, requester, "allow")

    provider = FakeProvider(
        [tool_plan(tool.name, text="hi"), final_plan("handled failure")]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Call the broken tool",
        provider=provider,
    )

    assert task.status == "succeeded"
    assert task.plan[0]["status"] == "failed"

    tool_calls = await list_task_tool_calls(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
    )
    assert tool_calls[0].status == "failed"


# ---------------------------------------------------------------------------
# Limits and loop prevention
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_max_iterations_is_enforced(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [
            tool_plan(tool.name, expression="1 + 1"),
            tool_plan(tool.name, expression="2 + 2"),
            tool_plan(tool.name, expression="3 + 3"),
        ]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Loop forever",
        provider=provider,
        limits=RuntimeLimits(max_iterations=2),
    )

    assert task.status == "failed"
    assert task.error_code == "max_iterations_exceeded"


@pytest.mark.asyncio
async def test_max_tool_calls_is_enforced(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [
            tool_plan(tool.name, expression="1 + 1"),
            tool_plan(tool.name, expression="2 + 2"),
            tool_plan(tool.name, expression="3 + 3"),
        ]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Too many tools",
        provider=provider,
        limits=RuntimeLimits(max_tool_calls=1),
    )

    assert task.status == "failed"
    assert task.error_code == "max_tool_calls_exceeded"


@pytest.mark.asyncio
async def test_repeated_identical_tool_call_is_stopped(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [
            tool_plan(tool.name, expression="1 + 1"),
            tool_plan(tool.name, expression="1 + 1"),
            tool_plan(tool.name, expression="1 + 1"),
        ]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Repeat",
        provider=provider,
    )

    assert task.status == "failed"
    assert task.error_code == "tool_loop_detected"


# ---------------------------------------------------------------------------
# Provider failures and invalid output
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provider_timeout_fails_task(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([AIProviderTimeoutError("timeout")])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
    )

    assert task.status == "failed"
    assert task.error_code == "provider_timeout"


@pytest.mark.asyncio
async def test_provider_unavailable_fails_task(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([AIProviderUnavailableError("down")])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
    )

    assert task.status == "failed"
    assert task.error_code == "provider_unavailable"


@pytest.mark.asyncio
async def test_provider_invalid_response_fails_task(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([AIProviderInvalidResponseError("bad")])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
    )

    assert task.status == "failed"
    assert task.error_code == "invalid_model_output"


@pytest.mark.asyncio
async def test_missing_structured_plan_fails_task(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([None])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
    )

    assert task.status == "failed"
    assert task.error_code == "invalid_model_output"


@pytest.mark.asyncio
async def test_invalid_plan_shape_fails_task(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([{"type": "tool_call"}])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
    )

    assert task.status == "failed"
    assert task.error_code == "invalid_plan"


@pytest.mark.asyncio
async def test_oversized_model_response_fails_task(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([final_plan("x" * 5_000)])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
        limits=RuntimeLimits(max_model_response_bytes=1_024),
    )

    assert task.status == "failed"
    assert task.error_code == "model_response_too_large"


@pytest.mark.asyncio
async def test_unconfigured_provider_fails_task(db_session, monkeypatch):
    from app.ai import registry
    from app.core.config import settings

    monkeypatch.setattr(settings, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    registry.reset_provider()

    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
    )

    assert task.status == "failed"
    assert task.error_code == "provider_not_configured"


# ---------------------------------------------------------------------------
# Approval-aware reasoning
# ---------------------------------------------------------------------------


async def _submit_paused_task(db_session, provider):
    organization, requester, agent, conversation, tool = await setup(
        db_session, effect="require_approval"
    )
    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="Use an approval-gated tool",
        provider=provider,
    )
    return organization, requester, agent, conversation, tool, task


@pytest.mark.asyncio
async def test_approval_gated_tool_pauses_the_task(db_session):
    provider = FakeProvider([tool_plan("calculator", expression="2 + 2")])

    (
        organization,
        _requester,
        _agent,
        _conversation,
        _tool,
        task,
    ) = await _submit_paused_task(db_session, provider)

    assert task.status == "awaiting_approval"

    tool_calls = await list_task_tool_calls(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
    )
    assert tool_calls[0].status == "awaiting_approval"

    execution = await db_session.scalar(
        select(ToolExecution).where(ToolExecution.id == tool_calls[0].execution_id)
    )
    assert execution.status == "awaiting_approval"

    approval = await db_session.scalar(
        select(ApprovalRequest).where(ApprovalRequest.execution_id == execution.id)
    )
    assert approval is not None
    assert approval.status == "pending"

    # No result is produced and no final answer is persisted before approval.
    assert task.final_response is None


@pytest.mark.asyncio
async def test_resume_without_approval_is_rejected(db_session):
    provider = FakeProvider([tool_plan("calculator", expression="2 + 2")])

    organization, requester, _agent, _conversation, _tool, task = (
        await _submit_paused_task(db_session, provider)
    )

    with pytest.raises(TaskNotResumableError):
        await resume_task(
            db_session,
            organization_id=organization.id,
            task_id=task.id,
            actor_id=requester.id,
            provider=provider,
        )


@pytest.mark.asyncio
async def test_approved_task_resumes_and_finishes(db_session):
    provider = FakeProvider(
        [tool_plan("calculator", expression="2 + 2"), final_plan("Four")]
    )

    (
        organization,
        requester,
        _agent,
        conversation,
        _tool,
        task,
    ) = await _submit_paused_task(db_session, provider)

    reviewer = await create_user(db_session, organization, role="admin")
    tool_call = (
        await list_task_tool_calls(
            db_session,
            organization_id=organization.id,
            task_id=task.id,
        )
    )[0]
    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == tool_call.execution_id
        )
    )

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    resumed = await resume_task(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
        actor_id=requester.id,
        provider=provider,
    )

    assert resumed.status == "succeeded"
    assert resumed.final_response == "Four"

    tool_calls = await list_task_tool_calls(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
    )
    assert tool_calls[0].status == "succeeded"

    messages = await list_messages(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
    )
    assert any(message.role == "assistant" for message in messages)


@pytest.mark.asyncio
async def test_rejected_approval_fails_the_task(db_session):
    provider = FakeProvider([tool_plan("calculator", expression="2 + 2")])

    organization, requester, _agent, _conversation, _tool, task = (
        await _submit_paused_task(db_session, provider)
    )

    reviewer = await create_user(db_session, organization, role="admin")
    tool_call = (
        await list_task_tool_calls(
            db_session,
            organization_id=organization.id,
            task_id=task.id,
        )
    )[0]
    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == tool_call.execution_id
        )
    )

    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="rejected",
    )

    result = await resume_task(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
        actor_id=requester.id,
        provider=provider,
    )

    assert result.status == "failed"
    assert result.error_code == "approval_rejected"


@pytest.mark.asyncio
async def test_expired_approval_fails_the_task(db_session):
    provider = FakeProvider([tool_plan("calculator", expression="2 + 2")])

    organization, requester, _agent, _conversation, _tool, task = (
        await _submit_paused_task(db_session, provider)
    )

    tool_call = (
        await list_task_tool_calls(
            db_session,
            organization_id=organization.id,
            task_id=task.id,
        )
    )[0]
    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == tool_call.execution_id
        )
    )
    approval.expires_at = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.flush()

    result = await resume_task(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
        actor_id=requester.id,
        provider=provider,
    )

    assert result.status == "failed"
    assert result.error_code == "approval_expired"


# ---------------------------------------------------------------------------
# Task cancellation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pending_task_can_be_cancelled(db_session):
    organization, requester, agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )

    task = AgentTask(
        organization_id=organization.id,
        conversation_id=conversation.id,
        agent_id=agent.id,
        created_by=requester.id,
        instruction="wait",
        status="pending",
    )
    db_session.add(task)
    await db_session.flush()

    cancelled = await cancel_task(
        db_session,
        organization_id=organization.id,
        task_id=task.id,
        actor_id=requester.id,
    )

    assert cancelled.status == "cancelled"
    assert cancelled.completed_at is not None


@pytest.mark.asyncio
async def test_terminal_task_cannot_be_cancelled(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    provider = FakeProvider([final_plan("done")])

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
    )

    with pytest.raises(TaskConflictError):
        await cancel_task(
            db_session,
            organization_id=organization.id,
            task_id=task.id,
            actor_id=requester.id,
        )


# ---------------------------------------------------------------------------
# Conversation isolation and idempotency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_conversations_are_organization_scoped(db_session):
    _organization_a, requester_a, _agent_a, conversation_a, _tool = await setup(
        db_session, with_tool=False
    )
    organization_b, _requester_b, _agent_b, _conversation_b, _tool_b = await setup(
        db_session, with_tool=False
    )

    assert (
        await get_conversation(
            db_session,
            organization_id=organization_b.id,
            conversation_id=conversation_a.id,
        )
        is None
    )
    conversations_b = await list_conversations(
        db_session, organization_id=organization_b.id
    )
    assert conversation_a.id not in {c.id for c in conversations_b}

    with pytest.raises(TaskNotFoundError):
        await submit_task(
            db_session,
            organization_id=organization_b.id,
            conversation_id=conversation_a.id,
            created_by=requester_a.id,
            instruction="cross-tenant",
            provider=FakeProvider([final_plan("nope")]),
        )


@pytest.mark.asyncio
async def test_tasks_are_organization_scoped(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, with_tool=False
    )
    other_organization, _other_user, _other_agent, _other_conversation, _t = (
        await setup(db_session, with_tool=False)
    )

    provider = FakeProvider([final_plan("hi")])
    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="hi",
        provider=provider,
    )

    assert (
        await get_task(
            db_session,
            organization_id=other_organization.id,
            task_id=task.id,
        )
        is None
    )


@pytest.mark.asyncio
async def test_conversation_requires_an_active_agent(db_session):
    organization = await create_organization(db_session)
    requester = await create_user(db_session, organization)
    inactive_agent = await create_agent(
        db_session, organization, requester, status="disabled"
    )

    with pytest.raises(ConversationConflictError):
        await create_conversation(
            db_session,
            organization_id=organization.id,
            agent_id=inactive_agent.id,
            created_by=requester.id,
        )


@pytest.mark.asyncio
async def test_idempotent_submission_returns_the_same_task(db_session):
    organization, requester, _agent, conversation, _tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider([final_plan("once")])

    first = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="do it once",
        idempotency_key="key-123",
        provider=provider,
    )

    # A second identical submission must not run the agent again.
    second = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="do it once",
        idempotency_key="key-123",
        provider=FakeProvider([]),
    )

    assert first.id == second.id

    tasks = (await db_session.scalars(select(AgentTask))).all()
    assert len(tasks) == 1
    assert len(provider.calls) == 1


# ---------------------------------------------------------------------------
# Audit consistency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_task_lifecycle_generates_audit_events(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [tool_plan(tool.name, expression="2 + 2"), final_plan("Four")]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="audit me",
        provider=provider,
    )

    events = (
        await db_session.scalars(
            select(AuditEvent).where(AuditEvent.target_id == str(task.id))
        )
    ).all()
    event_types = {event.event_type for event in events}

    assert {"task.created", "task.started", "task.succeeded"} <= event_types

    # No raw arguments, results or chain-of-thought leak into audit metadata.
    for event in events:
        for forbidden in ("arguments", "result", "reasoning", "prompt"):
            assert forbidden not in event.event_metadata


@pytest.mark.asyncio
async def test_tool_execution_audit_events_are_recorded(db_session):
    organization, requester, _agent, conversation, tool = await setup(
        db_session, effect="allow"
    )
    provider = FakeProvider(
        [tool_plan(tool.name, expression="2 + 2"), final_plan("Four")]
    )

    task = await submit_task(
        db_session,
        organization_id=organization.id,
        conversation_id=conversation.id,
        created_by=requester.id,
        instruction="audit tool",
        provider=provider,
    )

    tool_call = (
        await list_task_tool_calls(
            db_session,
            organization_id=organization.id,
            task_id=task.id,
        )
    )[0]

    events = (
        await db_session.scalars(
            select(AuditEvent).where(
                AuditEvent.target_id == str(tool_call.execution_id)
            )
        )
    ).all()
    event_types = {event.event_type for event in events}

    assert "tool_execution.requested" in event_types
    assert "tool_execution.started" in event_types
    assert "tool_execution.succeeded" in event_types
