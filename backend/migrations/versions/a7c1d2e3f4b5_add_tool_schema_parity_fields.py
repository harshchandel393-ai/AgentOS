"""add tool schema parity fields

Adds the Blueprint §8.2 tool columns that were missing from the registry:
``action``, ``risk`` and ``input_schema``. The existing ``tool_type`` column
already carries the adapter identity (surfaced as ``adapter_key``) and the
existing ``status`` column already carries the enabled/disabled flag
(surfaced as ``enabled``), so neither is migrated.

The migration is purely additive: every column is added with a
``server_default`` so existing rows are backfilled in place and no data or
constraint is destroyed.

Revision ID: a7c1d2e3f4b5
Revises: f1a2b3c4d5e6
Create Date: 2027-01-02 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c1d2e3f4b5"
down_revision: str | Sequence[str] | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tools",
        sa.Column(
            "action",
            sa.String(length=50),
            server_default="execute",
            nullable=False,
        ),
    )

    op.add_column(
        "tools",
        sa.Column(
            "risk",
            sa.String(length=20),
            server_default="medium",
            nullable=False,
        ),
    )

    op.add_column(
        "tools",
        sa.Column(
            "input_schema",
            sa.JSON(),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
    )

    op.create_check_constraint(
        "ck_tool_valid_risk",
        "tools",
        "risk IN ('low', 'medium', 'high', 'critical')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_tool_valid_risk",
        "tools",
        type_="check",
    )
    op.drop_column("tools", "input_schema")
    op.drop_column("tools", "risk")
    op.drop_column("tools", "action")
