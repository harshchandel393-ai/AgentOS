import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AgentTask(Base):
    """A single runtime task submitted to an organization agent.

    ``plan`` holds a bounded, safe representation of the agent's plan (tool
    names and statuses only). Internal chain-of-thought and raw model output
    are never persisted here or exposed through the API.
    """

    __tablename__ = "agent_tasks"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'awaiting_approval', "
            "'succeeded', 'failed', 'cancelled')",
            name="ck_agent_task_valid_status",
        ),
        UniqueConstraint(
            "organization_id",
            "idempotency_key",
            name="uq_agent_task_org_idempotency",
        ),
        Index(
            "ix_agent_task_org_created",
            "organization_id",
            "created_at",
        ),
        Index(
            "ix_agent_task_conversation_created",
            "conversation_id",
            "created_at",
        ),
        Index(
            "ix_agent_task_org_status",
            "organization_id",
            "status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )

    agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("agents.id", ondelete="RESTRICT"),
        nullable=False,
    )

    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    instruction: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
        server_default="pending",
        nullable=False,
    )

    final_response: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    plan: Mapped[list[Any] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    iteration_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    tool_call_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    idempotency_key: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    # Token accounting captured from the provider response (Blueprint §12.2).
    # Null means the provider reported no usage for this task; it never
    # defaults to zero, so "unknown" stays distinguishable from "no tokens".
    input_tokens: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    output_tokens: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    model: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    error_code: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
