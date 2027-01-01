"""Agent runtime API: conversations, tasks and approval-aware resumption.

All routes are nested under ``/organizations/{organization_id}`` and require an
active organization membership, so every resource is organization-scoped and
authorization-protected. Responses never expose internal chain-of-thought, raw
tool arguments or raw handler output.
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_capability
from app.core.pagination import (
    MAX_CURSOR_LENGTH,
    InvalidCursorError,
    decode_cursor,
    trim_page,
)
from app.core.rate_limit import EXECUTION_SCOPE, user_rate_limit
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.schemas.runtime import (
    ConversationCreate,
    ConversationMessageResponse,
    ConversationResponse,
    TaskCreate,
    TaskDetailResponse,
    TaskResponse,
    TaskStatus,
    TaskToolCallResponse,
)
from app.services.runtime_service import (
    ConversationConflictError,
    ConversationNotFoundError,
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
    list_tasks,
    resume_task,
    submit_task,
)

conversations_router = APIRouter(
    prefix="/organizations/{organization_id}/conversations",
    tags=["Agent Conversations"],
)

tasks_router = APIRouter(
    prefix="/organizations/{organization_id}/tasks",
    tags=["Agent Tasks"],
)


def _runtime_http_error(exc: Exception) -> HTTPException:
    """Translate a runtime service failure into a safe HTTP error."""

    if isinstance(
        exc,
        (ConversationNotFoundError, TaskNotFoundError),
    ):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )

    if isinstance(
        exc,
        (
            ConversationConflictError,
            TaskConflictError,
            TaskNotResumableError,
        ),
    ):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )

    if isinstance(exc, (ValueError, TypeError)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The request is invalid.",
        )

    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="The request could not be processed.",
    )


def _decode_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    if cursor is None:
        return None

    try:
        return decode_cursor(cursor)
    except InvalidCursorError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The pagination cursor is invalid.",
        ) from exc


@conversations_router.post(
    "",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization_conversation(
    organization_id: UUID,
    conversation_data: ConversationCreate,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Create a conversation bound to an active agent in the organization."""

    try:
        return await create_conversation(
            db,
            organization_id=organization_id,
            agent_id=conversation_data.agent_id,
            created_by=membership.user_id,
            title=conversation_data.title,
        )
    except (ConversationNotFoundError, ConversationConflictError) as exc:
        await db.rollback()
        raise _runtime_http_error(exc) from None


@conversations_router.get(
    "",
    response_model=list[ConversationResponse],
)
async def list_organization_conversations(
    organization_id: UUID,
    response: Response,
    agent_id: UUID | None = Query(default=None),
    cursor: str | None = Query(default=None, max_length=MAX_CURSOR_LENGTH),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """List organization conversations ordered by ``created_at``/``id`` desc."""

    decoded_cursor = _decode_cursor(cursor)

    conversations = await list_conversations(
        db,
        organization_id=organization_id,
        agent_id=agent_id,
        cursor=decoded_cursor,
        limit=limit + 1,
        offset=offset,
    )

    page, next_cursor = trim_page(conversations, limit=limit)

    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor

    return page


@conversations_router.get(
    "/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_organization_conversation(
    organization_id: UUID,
    conversation_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    conversation = await get_conversation(
        db,
        organization_id=organization_id,
        conversation_id=conversation_id,
    )

    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    return conversation


@conversations_router.get(
    "/{conversation_id}/messages",
    response_model=list[ConversationMessageResponse],
)
async def list_conversation_messages(
    organization_id: UUID,
    conversation_id: UUID,
    response: Response,
    cursor: str | None = Query(default=None, max_length=MAX_CURSOR_LENGTH),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve persisted, user-facing conversation history.

    Only safe messages (user/assistant and bounded tool/system notices) are
    stored, so internal chain-of-thought is never returned.
    """

    conversation = await get_conversation(
        db,
        organization_id=organization_id,
        conversation_id=conversation_id,
    )

    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    decoded_cursor = _decode_cursor(cursor)

    messages = await list_messages(
        db,
        organization_id=organization_id,
        conversation_id=conversation_id,
        cursor=decoded_cursor,
        limit=limit + 1,
        offset=offset,
    )

    page, next_cursor = trim_page(messages, limit=limit)

    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor

    return page


@conversations_router.post(
    "/{conversation_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_conversation_task(
    organization_id: UUID,
    conversation_id: UUID,
    task_data: TaskCreate,
    response: Response,
    _rate_limit: None = Depends(user_rate_limit(EXECUTION_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Submit an instruction to the conversation's agent.

    Returns ``202`` when the task paused awaiting human approval, otherwise
    ``201``. The body always carries the persisted task state.
    """

    try:
        task = await submit_task(
            db,
            organization_id=organization_id,
            conversation_id=conversation_id,
            created_by=membership.user_id,
            instruction=task_data.instruction,
            idempotency_key=task_data.idempotency_key,
        )
    except (
        ConversationNotFoundError,
        TaskNotFoundError,
        TaskConflictError,
    ) as exc:
        await db.rollback()
        raise _runtime_http_error(exc) from None

    if task.status == "awaiting_approval":
        response.status_code = status.HTTP_202_ACCEPTED

    return task


@tasks_router.get(
    "",
    response_model=list[TaskResponse],
)
async def list_organization_tasks(
    organization_id: UUID,
    response: Response,
    conversation_id: UUID | None = Query(default=None),
    task_status: TaskStatus | None = Query(default=None, alias="status"),
    cursor: str | None = Query(default=None, max_length=MAX_CURSOR_LENGTH),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """List organization tasks ordered by ``created_at``/``id`` desc."""

    decoded_cursor = _decode_cursor(cursor)

    tasks = await list_tasks(
        db,
        organization_id=organization_id,
        conversation_id=conversation_id,
        status_filter=task_status,
        cursor=decoded_cursor,
        limit=limit + 1,
        offset=offset,
    )

    page, next_cursor = trim_page(tasks, limit=limit)

    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor

    return page


@tasks_router.get(
    "/{task_id}",
    response_model=TaskDetailResponse,
)
async def get_organization_task(
    organization_id: UUID,
    task_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve a task's status, result and bounded tool-call metadata."""

    task = await get_task(
        db,
        organization_id=organization_id,
        task_id=task_id,
    )

    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found.",
        )

    tool_calls = await list_task_tool_calls(
        db,
        organization_id=organization_id,
        task_id=task_id,
    )

    return TaskDetailResponse(
        **TaskResponse.model_validate(task).model_dump(),
        tool_calls=[
            TaskToolCallResponse.model_validate(tool_call)
            for tool_call in tool_calls
        ],
    )


@tasks_router.post(
    "/{task_id}/cancel",
    response_model=TaskResponse,
)
async def cancel_organization_task(
    organization_id: UUID,
    task_id: UUID,
    _rate_limit: None = Depends(user_rate_limit(EXECUTION_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a pending, running or awaiting-approval task safely."""

    try:
        return await cancel_task(
            db,
            organization_id=organization_id,
            task_id=task_id,
            actor_id=membership.user_id,
        )
    except (TaskNotFoundError, TaskConflictError) as exc:
        await db.rollback()
        raise _runtime_http_error(exc) from None


@tasks_router.post(
    "/{task_id}/resume",
    response_model=TaskResponse,
)
async def resume_organization_task(
    organization_id: UUID,
    task_id: UUID,
    response: Response,
    _rate_limit: None = Depends(user_rate_limit(EXECUTION_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Resume a task paused for approval.

    The tool is executed only after a valid approval, and permissions are
    re-evaluated on continuation. A rejected or expired approval fails the task
    safely; a still-pending approval leaves it paused (``409``).
    """

    try:
        task = await resume_task(
            db,
            organization_id=organization_id,
            task_id=task_id,
            actor_id=membership.user_id,
        )
    except (
        TaskNotFoundError,
        TaskConflictError,
        TaskNotResumableError,
    ) as exc:
        await db.rollback()
        raise _runtime_http_error(exc) from None

    if task.status == "awaiting_approval":
        response.status_code = status.HTTP_202_ACCEPTED

    return task
