import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ApprovalRequest(Base):
    """A human approval binding one tool call to an exact argument set.

    ``args_hash`` fingerprints the arguments the approval was granted for, so
    an approval can never be reused for different content. ``tool_call_id``
    links the approval to the proposed tool call it authorizes (unique), and
    ``consumed_at`` records the moment the single-use approval was spent.
    ``rejected``, ``expired``, ``revoked`` and ``consumed`` are final states.
    """

    __tablename__ = "approval_requests"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired', "
            "'revoked', 'consumed')",
            name="ck_approval_request_valid_status",
        ),
        Index(
            "ix_approval_request_org_status",
            "organization_id",
            "status",
        ),
        Index(
            "ix_approval_request_org_status_expires",
            "organization_id",
            "status",
            "expires_at",
        ),
        Index(
            "ix_approval_request_execution",
            "execution_id",
            unique=True,
        ),
        Index(
            "ix_approval_request_tool_call",
            "tool_call_id",
            unique=True,
        ),
        Index(
            "ix_approval_request_org_created",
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

    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("tool_executions.id", ondelete="RESTRICT"),
        nullable=False,
    )

    tool_call_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("agent_task_tool_calls.id", ondelete="SET NULL"),
        nullable=True,
    )

    args_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    requested_by: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
        server_default="pending",
        nullable=False,
    )

    review_comment: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
