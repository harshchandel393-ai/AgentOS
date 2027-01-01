"""add AI runtime conversations and agent tasks

Revision ID: b7d1e4a2c9f0
Revises: f4c8b2a91d63
Create Date: 2026-12-31 10:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b7d1e4a2c9f0'
down_revision: str | Sequence[str] | None = 'f4c8b2a91d63'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'conversations',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('organization_id', sa.Uuid(), nullable=False),
        sa.Column('agent_id', sa.Uuid(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=True),
        sa.Column(
            'status',
            sa.String(length=20),
            server_default='active',
            nullable=False,
        ),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'archived')",
            name='ck_conversation_valid_status',
        ),
        sa.ForeignKeyConstraint(
            ['agent_id'], ['agents.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['created_by'], ['users.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['organization_id'], ['organizations.id'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_conversation_agent_created',
        'conversations',
        ['agent_id', 'created_at'],
        unique=False,
    )
    op.create_index(
        'ix_conversation_org_created',
        'conversations',
        ['organization_id', 'created_at'],
        unique=False,
    )

    op.create_table(
        'conversation_messages',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('organization_id', sa.Uuid(), nullable=False),
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('role', sa.String(length=20), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('message_metadata', sa.JSON(), nullable=True),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('user', 'assistant', 'system', 'tool')",
            name='ck_conversation_message_valid_role',
        ),
        sa.ForeignKeyConstraint(
            ['conversation_id'], ['conversations.id'], ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['organization_id'], ['organizations.id'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_conversation_message_conversation_created',
        'conversation_messages',
        ['conversation_id', 'created_at'],
        unique=False,
    )
    op.create_index(
        'ix_conversation_message_org_created',
        'conversation_messages',
        ['organization_id', 'created_at'],
        unique=False,
    )

    op.create_table(
        'agent_tasks',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('organization_id', sa.Uuid(), nullable=False),
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('agent_id', sa.Uuid(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        sa.Column('instruction', sa.Text(), nullable=False),
        sa.Column(
            'status',
            sa.String(length=30),
            server_default='pending',
            nullable=False,
        ),
        sa.Column('final_response', sa.Text(), nullable=True),
        sa.Column('plan', sa.JSON(), nullable=True),
        sa.Column(
            'iteration_count',
            sa.Integer(),
            server_default='0',
            nullable=False,
        ),
        sa.Column(
            'tool_call_count',
            sa.Integer(),
            server_default='0',
            nullable=False,
        ),
        sa.Column('idempotency_key', sa.String(length=128), nullable=True),
        sa.Column('error_code', sa.String(length=100), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'awaiting_approval', "
            "'succeeded', 'failed', 'cancelled')",
            name='ck_agent_task_valid_status',
        ),
        sa.ForeignKeyConstraint(
            ['agent_id'], ['agents.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['conversation_id'], ['conversations.id'], ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['created_by'], ['users.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['organization_id'], ['organizations.id'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'organization_id',
            'idempotency_key',
            name='uq_agent_task_org_idempotency',
        ),
    )
    op.create_index(
        'ix_agent_task_conversation_created',
        'agent_tasks',
        ['conversation_id', 'created_at'],
        unique=False,
    )
    op.create_index(
        'ix_agent_task_org_created',
        'agent_tasks',
        ['organization_id', 'created_at'],
        unique=False,
    )
    op.create_index(
        'ix_agent_task_org_status',
        'agent_tasks',
        ['organization_id', 'status'],
        unique=False,
    )

    op.create_table(
        'agent_task_tool_calls',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('organization_id', sa.Uuid(), nullable=False),
        sa.Column('task_id', sa.Uuid(), nullable=False),
        sa.Column('execution_id', sa.Uuid(), nullable=True),
        sa.Column('tool_id', sa.Uuid(), nullable=True),
        sa.Column('tool_name', sa.String(length=150), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('arguments', sa.JSON(), nullable=True),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('requested', 'succeeded', 'failed', 'blocked', "
            "'denied', 'awaiting_approval')",
            name='ck_agent_task_tool_call_valid_status',
        ),
        sa.ForeignKeyConstraint(
            ['execution_id'], ['tool_executions.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['organization_id'], ['organizations.id'], ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['task_id'], ['agent_tasks.id'], ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['tool_id'], ['tools.id'], ondelete='RESTRICT'
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_agent_task_tool_call_org_created',
        'agent_task_tool_calls',
        ['organization_id', 'created_at'],
        unique=False,
    )
    op.create_index(
        'ix_agent_task_tool_call_task_sequence',
        'agent_task_tool_calls',
        ['task_id', 'sequence'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        'ix_agent_task_tool_call_task_sequence',
        table_name='agent_task_tool_calls',
    )
    op.drop_index(
        'ix_agent_task_tool_call_org_created',
        table_name='agent_task_tool_calls',
    )
    op.drop_table('agent_task_tool_calls')

    op.drop_index('ix_agent_task_org_status', table_name='agent_tasks')
    op.drop_index('ix_agent_task_org_created', table_name='agent_tasks')
    op.drop_index(
        'ix_agent_task_conversation_created', table_name='agent_tasks'
    )
    op.drop_table('agent_tasks')

    op.drop_index(
        'ix_conversation_message_org_created',
        table_name='conversation_messages',
    )
    op.drop_index(
        'ix_conversation_message_conversation_created',
        table_name='conversation_messages',
    )
    op.drop_table('conversation_messages')

    op.drop_index('ix_conversation_org_created', table_name='conversations')
    op.drop_index('ix_conversation_agent_created', table_name='conversations')
    op.drop_table('conversations')
