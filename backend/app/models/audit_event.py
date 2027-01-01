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
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AuditEvent(Base):
    __tablename__ = "audit_events"

    __table_args__ = (
        CheckConstraint(
            "outcome IN ('success', 'failure', 'denied', 'pending')",
            name="ck_audit_event_valid_outcome",
        ),
        UniqueConstraint(
            "organization_id",
            "chain_sequence",
            name="uq_audit_event_org_sequence",
        ),
        Index(
            "ix_audit_event_org_created",
            "organization_id",
            "created_at",
        ),
        Index(
            "ix_audit_event_org_type",
            "organization_id",
            "event_type",
        ),
        Index(
            "ix_audit_event_actor_created",
            "actor_id",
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

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    event_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    target_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    target_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    outcome: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    # Tamper-evident hash chain (Blueprint §8.4). Events form one chain per
    # organization, ordered by ``chain_sequence``. ``hash`` is
    # ``SHA256(prev_hash || canonical_json(entry))`` and ``prev_hash`` is the
    # preceding event's ``hash`` (``None`` for the first event in a chain).
    # Legacy rows written before the chain existed may have null values.
    chain_sequence: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    prev_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
