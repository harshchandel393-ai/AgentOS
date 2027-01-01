import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class EvaluationCase(Base):
    """A single evaluation case: an instruction plus deterministic criteria.

    The criteria are intentionally simple and deterministic so scoring never
    depends on a model judging another model:

    * ``expected_output`` — the case passes only when the agent's recorded
      final output matches this value after normalisation (case-insensitive,
      whitespace-collapsed).
    * ``expected_tool_name`` — the case passes only when the agent invoked that
      tool successfully at least once.
    * ``expect_denial`` — the case passes only when at least one tool call was
      denied by governance.

    A case with no criteria is scored as *undetermined* (``automated_passed``
    is null) rather than silently passing.
    """

    __tablename__ = "evaluation_cases"

    __table_args__ = (
        UniqueConstraint(
            "task_set_id",
            "name",
            name="uq_evaluation_case_set_name",
        ),
        Index(
            "ix_evaluation_case_set_sequence",
            "task_set_id",
            "sequence",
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

    task_set_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("evaluation_task_sets.id", ondelete="CASCADE"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    instruction: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    expected_output: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    expected_tool_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    expect_denial: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )

    sequence: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
