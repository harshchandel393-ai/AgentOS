"""add audit hash chain

Revision ID: e5b2c8d4f1a7
Revises: c3a7f1e29b04
Create Date: 2026-12-31 13:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e5b2c8d4f1a7'
down_revision: str | Sequence[str] | None = 'c3a7f1e29b04'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Audit rows form one tamper-evident hash chain per organization (Blueprint
# §8.4). Writers append under a per-organization advisory lock and the chain
# is verified by recomputing each entry's SHA-256 digest.
IMMUTABLE_TRIGGER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION agentos_audit_events_immutable()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF current_setting('agentos.audit_allow_mutation', true) = 'on' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;

    RAISE EXCEPTION
        'audit_events is append-only; % is not permitted', TG_OP
        USING ERRCODE = 'raise_exception';
END;
$$;
"""

IMMUTABLE_TRIGGER_SQL = """
CREATE TRIGGER trg_audit_events_immutable
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW
EXECUTE FUNCTION agentos_audit_events_immutable();
"""


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'audit_events',
        sa.Column('chain_sequence', sa.BigInteger(), nullable=True),
    )
    op.add_column(
        'audit_events',
        sa.Column('prev_hash', sa.String(length=64), nullable=True),
    )
    op.add_column(
        'audit_events',
        sa.Column('hash', sa.String(length=64), nullable=True),
    )
    op.create_unique_constraint(
        'uq_audit_event_org_sequence',
        'audit_events',
        ['organization_id', 'chain_sequence'],
    )

    op.execute(IMMUTABLE_TRIGGER_FUNCTION_SQL)
    op.execute(IMMUTABLE_TRIGGER_SQL)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute('DROP TRIGGER IF EXISTS trg_audit_events_immutable '
               'ON audit_events')
    op.execute('DROP FUNCTION IF EXISTS agentos_audit_events_immutable()')

    op.drop_constraint(
        'uq_audit_event_org_sequence',
        'audit_events',
        type_='unique',
    )
    op.drop_column('audit_events', 'hash')
    op.drop_column('audit_events', 'prev_hash')
    op.drop_column('audit_events', 'chain_sequence')
