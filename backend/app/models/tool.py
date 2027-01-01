import uuid
from datetime import datetime
from typing import Any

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


class Tool(Base):
    __tablename__ = "tools"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "name",
            name="uq_tool_organization_name",
        ),
        CheckConstraint(
            "status IN ('active', 'disabled')",
            name="ck_tool_valid_status",
        ),
        CheckConstraint(
            "risk IN ('low', 'medium', 'high', 'critical')",
            name="ck_tool_valid_risk",
        ),
        Index(
            "ix_tool_organization_status",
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

    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Blueprint §8.2 ``adapter_key``: the registered adapter implementation.
    # Retained as the physical column name ``tool_type`` so existing stored
    # records and the execution resolver keep working unchanged; it is
    # surfaced as ``adapter_key`` on the model and API (see the property
    # below).
    tool_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    # Blueprint §8.2 ``action``: the operation this tool exposes. The current
    # adapter catalog exposes a single ``execute`` operation.
    action: Mapped[str] = mapped_column(
        String(50),
        default="execute",
        server_default="execute",
        nullable=False,
    )

    # Blueprint §8.2 ``risk``: the tool's risk classification. ``high`` and
    # ``critical`` escalate an otherwise-allowed execution into one that
    # requires human approval.
    risk: Mapped[str] = mapped_column(
        String(20),
        default="medium",
        server_default="medium",
        nullable=False,
    )

    # Blueprint §8.2 ``input_schema``: the accepted argument contract. Only
    # the safe, data-only JSON-Schema subset is accepted (no ``$ref``,
    # composition or remote documents).
    input_schema: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    configuration: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="active",
        server_default="active",
        nullable=False,
    )

    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    @property
    def adapter_key(self) -> str:
        """Blueprint §8.2 ``adapter_key``: the registered adapter.

        Backed by the existing ``tool_type`` column so that no stored record
        or API client has to change.
        """

        return self.tool_type

    @property
    def enabled(self) -> bool:
        """Blueprint §8.2 ``enabled``: whether the tool can be used.

        Derived from ``status`` so enable/disable stays a single source of
        truth.
        """

        return self.status == "active"
