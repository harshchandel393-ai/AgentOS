"""add approval revoke and single-use consume

Revision ID: a1f7c2e4b9d6
Revises: e5b2c8d4f1a7
Create Date: 2026-12-31 14:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a1f7c2e4b9d6'
down_revision: str | Sequence[str] | None = 'e5b2c8d4f1a7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # The approval state machine gains the final ``revoked`` and ``consumed``
    # states (Blueprint §3.3).
    op.drop_constraint(
        'ck_approval_request_valid_status',
        'approval_requests',
        type_='check',
    )
    op.create_check_constraint(
        'ck_approval_request_valid_status',
        'approval_requests',
        "status IN ('pending', 'approved', 'rejected', 'expired', "
        "'revoked', 'consumed')",
    )

    # ``args_hash`` binds an approval to the exact arguments that were
    # previewed; ``tool_call_id`` links the approval to the proposed tool call
    # it authorizes (unique); ``consumed_at`` records the single-use spend.
    op.add_column(
        'approval_requests',
        sa.Column('tool_call_id', sa.Uuid(), nullable=True),
    )
    op.add_column(
        'approval_requests',
        sa.Column('args_hash', sa.String(length=64), nullable=True),
    )
    op.add_column(
        'approval_requests',
        sa.Column(
            'consumed_at',
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.create_foreign_key(
        'fk_approval_request_tool_call',
        'approval_requests',
        'agent_task_tool_calls',
        ['tool_call_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_index(
        'ix_approval_request_tool_call',
        'approval_requests',
        ['tool_call_id'],
        unique=True,
    )
    op.create_index(
        'ix_approval_request_org_status_expires',
        'approval_requests',
        ['organization_id', 'status', 'expires_at'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        'ix_approval_request_org_status_expires',
        table_name='approval_requests',
    )
    op.drop_index(
        'ix_approval_request_tool_call',
        table_name='approval_requests',
    )
    op.drop_constraint(
        'fk_approval_request_tool_call',
        'approval_requests',
        type_='foreignkey',
    )
    op.drop_column('approval_requests', 'consumed_at')
    op.drop_column('approval_requests', 'args_hash')
    op.drop_column('approval_requests', 'tool_call_id')

    op.drop_constraint(
        'ck_approval_request_valid_status',
        'approval_requests',
        type_='check',
    )
    op.create_check_constraint(
        'ck_approval_request_valid_status',
        'approval_requests',
        "status IN ('pending', 'approved', 'rejected', 'expired')",
    )
