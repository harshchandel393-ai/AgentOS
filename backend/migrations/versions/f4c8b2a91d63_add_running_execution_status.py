"""add running status to tool executions

Revision ID: f4c8b2a91d63
Revises: d899917abd64
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f4c8b2a91d63"
down_revision: str | Sequence[str] | None = "d899917abd64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_tool_execution_valid_status",
        "tool_executions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_tool_execution_valid_status",
        "tool_executions",
        "status IN "
        "('pending', 'running', 'blocked', 'awaiting_approval', "
        "'succeeded', 'failed')",
    )


def downgrade() -> None:
    running_count = op.get_bind().exec_driver_sql(
        "SELECT COUNT(*) FROM tool_executions WHERE status = 'running'"
    ).scalar_one()

    if running_count:
        raise RuntimeError(
            "Cannot downgrade while running tool executions exist."
        )

    op.drop_constraint(
        "ck_tool_execution_valid_status",
        "tool_executions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_tool_execution_valid_status",
        "tool_executions",
        "status IN "
        "('pending', 'blocked', 'awaiting_approval', 'succeeded', 'failed')",
    )
