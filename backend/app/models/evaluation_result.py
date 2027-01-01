import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class EvaluationResult(Base):
    """The recorded outcome of one evaluation case within a run.

    Automated scoring and human review are kept strictly separate:

    * ``automated_*`` is produced by the deterministic scorer from the agent's
      *recorded* output and tool-call statuses.
    * ``human_*`` is only ever populated by an explicit human review action and
      is null until then.

    Neither field is ever fabricated; a case without deterministic criteria
    leaves ``automated_passed`` null.
    """

    __tablename__ = "evaluation_results"

    __table_args__ = (
        Index(
            "ix_evaluation_result_run",
            "organization_id",
            "run_id",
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

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )

    case_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("evaluation_cases.id", ondelete="SET NULL"),
        nullable=True,
    )

    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("agent_tasks.id", ondelete="SET NULL"),
        nullable=True,
    )

    case_name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    actual_output: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    automated_passed: Mapped[bool | None] = mapped_column(
        Boolean,
        nullable=True,
    )

    automated_score: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=5, scale=4),
        nullable=True,
    )

    automated_reason: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    denied_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    tool_error_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    human_passed: Mapped[bool | None] = mapped_column(
        Boolean,
        nullable=True,
    )

    human_notes: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
