"""Agent task submission, retrieval, cancellation and approval-aware resume.

Task submission reuses the existing execution gateway end to end: the runtime
never executes a tool directly. All queries are organization-scoped.
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import AIProvider
from app.models.agent import Agent
from app.models.agent_task import AgentTask
from app.models.agent_task_tool_call import AgentTaskToolCall
from app.models.approval_request import ApprovalRequest
from app.models.conversation import Conversation
from app.models.conversation_message import ConversationMessage
from app.services.audit_service import record_audit_event
from app.services.execution_service.gateway import (
    ExecutionGatewayError,
    continue_approved_execution,
    get_execution,
)
from app.services.runtime_service.limits import RuntimeLimits
from app.services.runtime_service.runtime import (
    execute_agent_task,
    finalize_task,
    render_observation,
)

# Statuses from which a task may still be cancelled.
CANCELLABLE_STATUSES = ("pending", "running", "awaiting_approval")


class TaskError(Exception):
    """Base exception for agent task failures."""


class TaskNotFoundError(TaskError):
    """Raised when a conversation, agent or task cannot be found."""


class TaskConflictError(TaskError):
    """Raised when a task is not in a state that allows the operation."""


class TaskNotResumableError(TaskError):
    """Raised when an awaiting-approval task cannot be resumed yet."""


async def _load_agent(
    db: AsyncSession,
    *,
    organization_id: UUID,
    agent_id: UUID,
) -> Agent | None:
    return await db.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.organization_id == organization_id,
        )
    )


async def get_task(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_id: UUID,
) -> AgentTask | None:
    return await db.scalar(
        select(AgentTask)
        .where(
            AgentTask.id == task_id,
            AgentTask.organization_id == organization_id,
        )
        .execution_options(populate_existing=True)
    )


async def list_tasks(
    db: AsyncSession,
    *,
    organization_id: UUID,
    conversation_id: UUID | None = None,
    status_filter: str | None = None,
    cursor: tuple[datetime, UUID] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AgentTask]:
    """Return organization-scoped tasks in stable reverse order.

    Ordering is ``created_at DESC, id DESC``; when ``cursor`` is supplied,
    keyset pagination is used and ``offset`` is ignored.
    """

    query = select(AgentTask).where(
        AgentTask.organization_id == organization_id
    )

    if conversation_id is not None:
        query = query.where(AgentTask.conversation_id == conversation_id)

    if status_filter is not None:
        query = query.where(AgentTask.status == status_filter)

    if cursor is not None:
        cursor_created_at, cursor_id = cursor
        query = query.where(
            or_(
                AgentTask.created_at < cursor_created_at,
                and_(
                    AgentTask.created_at == cursor_created_at,
                    AgentTask.id < cursor_id,
                ),
            )
        )

    query = query.order_by(
        AgentTask.created_at.desc(),
        AgentTask.id.desc(),
    ).limit(limit)

    if cursor is None:
        query = query.offset(offset)

    return list((await db.scalars(query)).all())


async def list_task_tool_calls(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_id: UUID,
) -> list[AgentTaskToolCall]:
    """Return a task's tool-call metadata in execution order."""

    rows = await db.scalars(
        select(AgentTaskToolCall)
        .where(
            AgentTaskToolCall.organization_id == organization_id,
            AgentTaskToolCall.task_id == task_id,
        )
        .order_by(AgentTaskToolCall.sequence)
    )

    return list(rows.all())


async def _find_task_by_idempotency_key(
    db: AsyncSession,
    *,
    organization_id: UUID,
    idempotency_key: str,
) -> AgentTask | None:
    return await db.scalar(
        select(AgentTask).where(
            AgentTask.organization_id == organization_id,
            AgentTask.idempotency_key == idempotency_key,
        )
    )


async def submit_task(
    db: AsyncSession,
    *,
    organization_id: UUID,
    conversation_id: UUID,
    created_by: UUID,
    instruction: str,
    idempotency_key: str | None = None,
    provider: AIProvider | None = None,
    limits: RuntimeLimits | None = None,
) -> AgentTask:
    """Submit an instruction to a conversation's agent and run it.

    Runs the reasoning loop through the existing execution gateway, so every
    tool call is independently authorized, policy-checked, approval-gated and
    audited. When a tool requires approval the task is persisted in the
    ``awaiting_approval`` state and returned without executing the tool.
    """

    conversation = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.organization_id == organization_id,
        )
    )

    if conversation is None:
        raise TaskNotFoundError("Conversation not found.")

    if conversation.status != "active":
        raise TaskConflictError(
            "Tasks can only be submitted to active conversations."
        )

    agent = await _load_agent(
        db,
        organization_id=organization_id,
        agent_id=conversation.agent_id,
    )

    if agent is None:
        raise TaskNotFoundError("Agent not found.")

    if agent.status != "active":
        raise TaskConflictError("The conversation's agent is not active.")

    if idempotency_key is not None:
        existing = await _find_task_by_idempotency_key(
            db,
            organization_id=organization_id,
            idempotency_key=idempotency_key,
        )

        if existing is not None:
            # An existing task is returned as-is and is never re-executed.
            return existing

    task = AgentTask(
        organization_id=organization_id,
        conversation_id=conversation.id,
        agent_id=agent.id,
        created_by=created_by,
        instruction=instruction,
        status="pending",
        idempotency_key=idempotency_key,
    )

    db.add(task)

    message = ConversationMessage(
        organization_id=organization_id,
        conversation_id=conversation.id,
        role="user",
        content=instruction,
    )

    db.add(message)

    try:
        await db.flush()

        await record_audit_event(
            db,
            organization_id=organization_id,
            actor_id=created_by,
            event_type="task.created",
            target_type="agent_task",
            target_id=str(task.id),
            outcome="success",
            metadata={"task_id": str(task.id)},
        )

        await db.commit()
    except IntegrityError:
        await db.rollback()

        if idempotency_key is not None:
            existing = await _find_task_by_idempotency_key(
                db,
                organization_id=organization_id,
                idempotency_key=idempotency_key,
            )

            if existing is not None:
                return existing

        raise TaskConflictError(
            "The task conflicts with existing database state."
        ) from None
    except Exception:
        await db.rollback()
        raise

    return await execute_agent_task(
        db,
        task=task,
        agent=agent,
        provider=provider,
        limits=limits,
    )


async def cancel_task(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_id: UUID,
    actor_id: UUID,
) -> AgentTask:
    """Cancel a task that is still pending, running or awaiting approval.

    The transition uses a conditional ``UPDATE`` so a task that already
    reached a terminal state is never clobbered.
    """

    task = await get_task(
        db,
        organization_id=organization_id,
        task_id=task_id,
    )

    if task is None:
        raise TaskNotFoundError("Task not found.")

    if task.status not in CANCELLABLE_STATUSES:
        raise TaskConflictError("The task is not in a cancellable state.")

    result = await db.execute(
        update(AgentTask)
        .where(
            AgentTask.id == task_id,
            AgentTask.organization_id == organization_id,
            AgentTask.status.in_(CANCELLABLE_STATUSES),
        )
        .values(status="cancelled", completed_at=datetime.now(UTC))
    )

    if result.rowcount != 1:
        await db.rollback()
        raise TaskConflictError("The task is not in a cancellable state.")

    await db.commit()

    task = await get_task(
        db,
        organization_id=organization_id,
        task_id=task_id,
    )

    if task is None:
        raise TaskNotFoundError("Task not found.")

    await record_audit_event(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        event_type="task.cancelled",
        target_type="agent_task",
        target_id=str(task.id),
        outcome="success",
        metadata={
            "task_id": str(task.id),
            "conversation_id": str(task.conversation_id),
        },
    )

    await db.commit()
    return task


async def resume_task(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_id: UUID,
    actor_id: UUID,
    provider: AIProvider | None = None,
    limits: RuntimeLimits | None = None,
) -> AgentTask:
    """Resume a task paused for approval.

    The paused tool call is executed through ``continue_approved_execution``,
    which re-evaluates permissions before running the handler. A rejected or
    expired approval fails the task safely; an approval that is still pending
    leaves the task paused. Nothing is executed before a valid approval.
    """

    task = await get_task(
        db,
        organization_id=organization_id,
        task_id=task_id,
    )

    if task is None:
        raise TaskNotFoundError("Task not found.")

    if task.status != "awaiting_approval":
        raise TaskConflictError("The task is not awaiting approval.")

    agent = await _load_agent(
        db,
        organization_id=organization_id,
        agent_id=task.agent_id,
    )

    if agent is None or agent.status != "active":
        raise TaskConflictError("The conversation's agent is not available.")

    tool_call = await db.scalar(
        select(AgentTaskToolCall)
        .where(
            AgentTaskToolCall.organization_id == organization_id,
            AgentTaskToolCall.task_id == task.id,
            AgentTaskToolCall.status == "awaiting_approval",
        )
        .order_by(AgentTaskToolCall.sequence.desc())
        .limit(1)
    )

    if tool_call is None or tool_call.execution_id is None:
        raise TaskConflictError(
            "The task has no tool call awaiting approval."
        )

    execution = await get_execution(
        db,
        organization_id=organization_id,
        execution_id=tool_call.execution_id,
    )

    if execution is None:
        raise TaskConflictError(
            "The pending execution for this task no longer exists."
        )

    approval = await db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.organization_id == organization_id,
            ApprovalRequest.execution_id == execution.id,
        )
    )

    if approval is None:
        raise TaskNotResumableError(
            "No approval request exists for the pending tool call."
        )

    if approval.status == "rejected":
        return await _fail_awaiting_tool_call(
            db,
            task=task,
            tool_call=tool_call,
            error_code="approval_rejected",
            error_message=(
                "The approval request for the pending tool call was rejected."
            ),
        )

    if approval.status == "expired" or (
        approval.status == "pending"
        and approval.expires_at <= datetime.now(UTC)
    ):
        return await _fail_awaiting_tool_call(
            db,
            task=task,
            tool_call=tool_call,
            error_code="approval_expired",
            error_message=(
                "The approval request for the pending tool call expired."
            ),
        )

    if approval.status != "approved":
        raise TaskNotResumableError(
            "The approval request has not been granted."
        )

    sink: dict[str, object] = {}

    try:
        execution = await continue_approved_execution(
            db,
            organization_id=organization_id,
            execution_id=execution.id,
            actor_id=actor_id,
            arguments=dict(tool_call.arguments or {}),
            result_sink=sink,
        )
    except ExecutionGatewayError as exc:
        await db.rollback()
        raise TaskNotResumableError(
            "The approved execution could not be resumed."
        ) from exc

    if execution.status == "succeeded":
        tool_call.status = "succeeded"
        observation = render_observation(
            tool_call.tool_name,
            sink.get("result"),
        )
    elif execution.status == "blocked":
        tool_call.status = "denied"
        observation = (
            f"Tool '{tool_call.tool_name}' was denied by the organization's "
            "permission policy."
        )
    else:
        tool_call.status = "failed"
        observation = f"Tool '{tool_call.tool_name}' failed to execute."

    tool_call.completed_at = datetime.now(UTC)
    task.status = "running"
    await db.commit()

    return await execute_agent_task(
        db,
        task=task,
        agent=agent,
        provider=provider,
        limits=limits,
        initial_observation=observation,
        resumed=True,
    )


async def _fail_awaiting_tool_call(
    db: AsyncSession,
    *,
    task: AgentTask,
    tool_call: AgentTaskToolCall,
    error_code: str,
    error_message: str,
) -> AgentTask:
    """Fail a paused task whose approval was rejected or expired."""

    tool_call.status = "denied"
    tool_call.completed_at = datetime.now(UTC)
    await db.commit()

    return await finalize_task(
        db,
        task=task,
        status="failed",
        outcome="failure",
        event_type="task.failed",
        error_code=error_code,
        error_message=error_message,
    )
