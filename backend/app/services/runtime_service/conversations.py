"""Organization-scoped conversation management.

Every lookup is scoped by ``organization_id`` so a conversation can never be
read or mutated across tenants. Only safe, user-facing messages are stored.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.conversation import Conversation
from app.models.conversation_message import ConversationMessage
from app.services.audit_service import record_audit_event


class ConversationError(Exception):
    """Base exception for conversation failures."""


class ConversationNotFoundError(ConversationError):
    """Raised when an agent or conversation is not found in the organization."""


class ConversationConflictError(ConversationError):
    """Raised when a conversation or its agent is not usable."""


async def create_conversation(
    db: AsyncSession,
    *,
    organization_id: UUID,
    agent_id: UUID,
    created_by: UUID,
    title: str | None = None,
) -> Conversation:
    """Create a conversation bound to an active organization agent."""

    agent = await db.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.organization_id == organization_id,
        )
    )

    if agent is None:
        raise ConversationNotFoundError("Agent not found.")

    if agent.status != "active":
        raise ConversationConflictError(
            "Conversations can only be created for active agents."
        )

    conversation = Conversation(
        organization_id=organization_id,
        agent_id=agent.id,
        created_by=created_by,
        title=title,
        status="active",
    )

    db.add(conversation)
    await db.flush()

    await record_audit_event(
        db,
        organization_id=organization_id,
        actor_id=created_by,
        event_type="conversation.created",
        target_type="conversation",
        target_id=str(conversation.id),
        outcome="success",
        metadata={"conversation_id": str(conversation.id)},
    )

    await db.commit()
    await db.refresh(conversation)
    return conversation


async def list_conversations(
    db: AsyncSession,
    *,
    organization_id: UUID,
    agent_id: UUID | None = None,
    cursor: tuple[datetime, UUID] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Conversation]:
    """Return organization-scoped conversations in stable reverse order.

    Ordering is ``created_at DESC, id DESC``; when ``cursor`` is supplied,
    keyset pagination is used and ``offset`` is ignored. Callers must
    authenticate and authorize the request.
    """

    query = select(Conversation).where(
        Conversation.organization_id == organization_id
    )

    if agent_id is not None:
        query = query.where(Conversation.agent_id == agent_id)

    if cursor is not None:
        cursor_created_at, cursor_id = cursor
        query = query.where(
            or_(
                Conversation.created_at < cursor_created_at,
                and_(
                    Conversation.created_at == cursor_created_at,
                    Conversation.id < cursor_id,
                ),
            )
        )

    query = query.order_by(
        Conversation.created_at.desc(),
        Conversation.id.desc(),
    ).limit(limit)

    if cursor is None:
        query = query.offset(offset)

    return list((await db.scalars(query)).all())


async def get_conversation(
    db: AsyncSession,
    *,
    organization_id: UUID,
    conversation_id: UUID,
) -> Conversation | None:
    return await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.organization_id == organization_id,
        )
    )


async def list_messages(
    db: AsyncSession,
    *,
    organization_id: UUID,
    conversation_id: UUID,
    cursor: tuple[datetime, UUID] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[ConversationMessage]:
    """Return a conversation's persisted, user-facing messages.

    Ordering is ``created_at DESC, id DESC``; when ``cursor`` is supplied,
    keyset pagination is used and ``offset`` is ignored.
    """

    query = select(ConversationMessage).where(
        ConversationMessage.organization_id == organization_id,
        ConversationMessage.conversation_id == conversation_id,
    )

    if cursor is not None:
        cursor_created_at, cursor_id = cursor
        query = query.where(
            or_(
                ConversationMessage.created_at < cursor_created_at,
                and_(
                    ConversationMessage.created_at == cursor_created_at,
                    ConversationMessage.id < cursor_id,
                ),
            )
        )

    query = query.order_by(
        ConversationMessage.created_at.desc(),
        ConversationMessage.id.desc(),
    ).limit(limit)

    if cursor is None:
        query = query.offset(offset)

    return list((await db.scalars(query)).all())
