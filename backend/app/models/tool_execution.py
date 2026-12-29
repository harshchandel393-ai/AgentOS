import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ToolExecution(Base):
    __tablename__ = "tool_executions"

    __table_args__ = (
        CheckConstraint(
            "status IN "
            "('pending', 'running', 'blocked', 'awaiting_approval', 'succeeded', 'failed')",
            name="ck_tool_execution_valid_status",
        ),
        CheckConstraint(
            "permission_decision IN ('allow', 'require_approval', 'deny')",
            name="ck_tool_execution_valid_decision",
        ),
        UniqueConstraint(
            "organization_id",
            "idempotency_key",
            name="uq_tool_execution_org_idempotency",
        ),
        Index(
            "ix_tool_execution_org_created",
            "organization_id",
            "created_at",
        ),
        Index(
            "ix_tool_execution_agent_created",
            "agent_id",
            "created_at",
        ),
        Index(
            "ix_tool_execution_status",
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

    agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("agents.id", ondelete="RESTRICT"),
        nullable=False,
    )

    tool_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("tools.id", ondelete="RESTRICT"),
        nullable=False,
    )

    requested_by: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    action: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    resource: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )

    permission_decision: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    permission_reason: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
        server_default="pending",
        nullable=False,
    )

    idempotency_key: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    input_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    result_metadata: Mapped[dict | None] = mapped_column(
        JSON,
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
