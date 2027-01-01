import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

# Lifecycle of a single tool call made by the runtime on behalf of a task.
TASK_TOOL_CALL_STATUSES = (
    "requested",
    "succeeded",
    "failed",
    "blocked",
    "denied",
    "awaiting_approval",
)


class AgentTaskToolCall(Base):
    """Safe tool-call metadata linking a task to an execution record.

    ``arguments`` is retained **only** so an awaiting-approval tool call can be
    resumed with the exact, fingerprinted arguments the gateway requires. It is
    internal state: it is never serialized by any response schema and never
    logged.
    """

    __tablename__ = "agent_task_tool_calls"

    __table_args__ = (
        CheckConstraint(
            "status IN ('requested', 'succeeded', 'failed', 'blocked', "
            "'denied', 'awaiting_approval')",
            name="ck_agent_task_tool_call_valid_status",
        ),
        Index(
            "ix_agent_task_tool_call_task_sequence",
            "task_id",
            "sequence",
        ),
        Index(
            "ix_agent_task_tool_call_org_created",
            "organization_id",
            "created_at",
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

    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("agent_tasks.id", ondelete="CASCADE"),
        nullable=False,
    )

    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tool_executions.id", ondelete="RESTRICT"),
        nullable=True,
    )

    tool_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tools.id", ondelete="RESTRICT"),
        nullable=True,
    )

    tool_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    sequence: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    arguments: Mapped[dict[str, Any] | None] = mapped_column(
        JSON,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
