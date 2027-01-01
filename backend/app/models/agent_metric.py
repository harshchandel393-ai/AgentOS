import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AgentMetric(Base):
    """A daily, per-agent analytics rollup (Blueprint §8.2).

    The row set is **rebuildable** from the source tables (``agent_tasks`` and
    ``tool_executions``): ``runs``/``failures`` and the token totals are derived
    from agent tasks, ``denials`` from denied tool executions. The rebuild is an
    idempotent upsert, so recomputing a day never double-counts.

    ``estimated_cost`` is nullable and is *always* an estimate: it is
    ``tokens × price`` for a price table version recorded in
    ``price_source``/``price_version``/``currency``. When the model's price is
    unknown the estimate is left empty rather than invented.
    """

    __tablename__ = "agent_metrics"

    __table_args__ = (
        CheckConstraint("runs >= 0", name="ck_agent_metric_runs_non_negative"),
        CheckConstraint(
            "failures >= 0", name="ck_agent_metric_failures_non_negative"
        ),
        CheckConstraint(
            "denials >= 0", name="ck_agent_metric_denials_non_negative"
        ),
        CheckConstraint(
            "input_tokens >= 0",
            name="ck_agent_metric_input_tokens_non_negative",
        ),
        CheckConstraint(
            "output_tokens >= 0",
            name="ck_agent_metric_output_tokens_non_negative",
        ),
        Index("ix_agent_metric_org_day", "organization_id", "day"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=True,
    )

    agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("agents.id", ondelete="CASCADE"),
        primary_key=True,
    )

    day: Mapped[date] = mapped_column(
        Date,
        primary_key=True,
    )

    runs: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    failures: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    denials: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    input_tokens: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        server_default="0",
        nullable=False,
    )

    output_tokens: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        server_default="0",
        nullable=False,
    )

    estimated_cost: Mapped[Decimal | None] = mapped_column(
        Numeric(precision=12, scale=6),
        nullable=True,
    )

    price_source: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    price_version: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    currency: Mapped[str | None] = mapped_column(
        String(3),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
