"""add analytics metrics and evaluation tables

Blueprint Phase 12 (Analytics and evaluation). This migration is purely
additive:

* ``agent_tasks.input_tokens`` / ``output_tokens`` / ``model`` — the token
  accounting captured from the provider response (Blueprint §12.2). These are
  nullable so historical tasks honestly report "unknown" rather than zero.
* ``agent_metrics`` — the Blueprint §8.2 daily rollup keyed
  ``(organization_id, agent_id, day)`` with ``runs``/``failures``/``denials``,
  ``input_tokens``/``output_tokens`` and a nullable ``estimated_cost``. The
  pricing provenance (``price_source``/``price_version``/``currency``) is
  retained alongside the estimate so an estimate can always be traced back to
  the price table it was computed from.
* ``evaluation_task_sets`` / ``evaluation_cases`` / ``evaluation_runs`` /
  ``evaluation_results`` — the MVP evaluation task-set, run and scoring tables.

Every new tenant-scoped table is registered for row-level security exactly like
the tables added by ``b2e8d3f5a7c1`` (``tenant_isolation`` policy + grants to
the non-owner ``agentos_app`` role, when that role exists). All new columns are
nullable or server-defaulted, so no existing row is rewritten.

Revision ID: c8f3a1d92e47
Revises: a7c1d2e3f4b5
Create Date: 2027-01-02 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8f3a1d92e47"
down_revision: str | Sequence[str] | None = "a7c1d2e3f4b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


APP_ROLE = "agentos_app"
TENANT_POLICY = "tenant_isolation"

# Tenant-scoped tables introduced by this migration. They are registered for
# row-level security in the same way as the tables in ``b2e8d3f5a7c1``.
TENANT_TABLES: tuple[str, ...] = (
    "agent_metrics",
    "evaluation_task_sets",
    "evaluation_cases",
    "evaluation_runs",
    "evaluation_results",
)

GRANT_TABLES_SQL = f"""
DO $$
DECLARE
    target text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        FOREACH target IN ARRAY ARRAY[
            'agent_metrics',
            'evaluation_task_sets',
            'evaluation_cases',
            'evaluation_runs',
            'evaluation_results'
        ] LOOP
            EXECUTE format(
                'GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO {APP_ROLE}',
                target
            );
        END LOOP;
    END IF;
END
$$;
"""


def _tenant_policy_statements(table: str) -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        (
            f"CREATE POLICY {TENANT_POLICY} ON {table} "
            "USING (organization_id = "
            "current_setting('app.org_id', true)::uuid) "
            "WITH CHECK (organization_id = "
            "current_setting('app.org_id', true)::uuid)"
        ),
    ]


def upgrade() -> None:
    """Upgrade schema."""

    # --- Token accounting on agent tasks (Blueprint §12.2) -----------------
    op.add_column(
        "agent_tasks",
        sa.Column("input_tokens", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "agent_tasks",
        sa.Column("output_tokens", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "agent_tasks",
        sa.Column("model", sa.String(length=100), nullable=True),
    )

    # --- agent_metrics daily rollup (Blueprint §8.2) -----------------------
    op.create_table(
        "agent_metrics",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "runs", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column(
            "failures", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column(
            "denials", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column(
            "input_tokens",
            sa.BigInteger(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "output_tokens",
            sa.BigInteger(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "estimated_cost", sa.Numeric(precision=12, scale=6), nullable=True
        ),
        sa.Column("price_source", sa.String(length=200), nullable=True),
        sa.Column("price_version", sa.String(length=50), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("runs >= 0", name="ck_agent_metric_runs_non_negative"),
        sa.CheckConstraint(
            "failures >= 0", name="ck_agent_metric_failures_non_negative"
        ),
        sa.CheckConstraint(
            "denials >= 0", name="ck_agent_metric_denials_non_negative"
        ),
        sa.CheckConstraint(
            "input_tokens >= 0", name="ck_agent_metric_input_tokens_non_negative"
        ),
        sa.CheckConstraint(
            "output_tokens >= 0",
            name="ck_agent_metric_output_tokens_non_negative",
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["agents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint(
            "organization_id",
            "agent_id",
            "day",
            name="pk_agent_metrics",
        ),
    )
    op.create_index(
        "ix_agent_metric_org_day",
        "agent_metrics",
        ["organization_id", "day"],
        unique=False,
    )

    # --- Evaluation task sets and cases ------------------------------------
    op.create_table(
        "evaluation_task_sets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "name",
            name="uq_evaluation_task_set_org_name",
        ),
    )
    op.create_index(
        "ix_evaluation_task_set_org_created",
        "evaluation_task_sets",
        ["organization_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "evaluation_cases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("task_set_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False),
        sa.Column("expected_output", sa.Text(), nullable=True),
        sa.Column("expected_tool_name", sa.String(length=150), nullable=True),
        sa.Column(
            "expect_denial",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_set_id"], ["evaluation_task_sets.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "task_set_id", "name", name="uq_evaluation_case_set_name"
        ),
    )
    op.create_index(
        "ix_evaluation_case_set_sequence",
        "evaluation_cases",
        ["task_set_id", "sequence"],
        unique=False,
    )

    # --- Evaluation runs and per-case results ------------------------------
    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("task_set_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="pending",
            nullable=False,
        ),
        sa.Column(
            "total_cases",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "passed_cases",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "failed_cases",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')",
            name="ck_evaluation_run_valid_status",
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["agents.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_set_id"], ["evaluation_task_sets.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evaluation_run_org_created",
        "evaluation_runs",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_evaluation_run_org_status",
        "evaluation_runs",
        ["organization_id", "status"],
        unique=False,
    )

    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("case_name", sa.String(length=200), nullable=False),
        sa.Column("actual_output", sa.Text(), nullable=True),
        sa.Column("automated_passed", sa.Boolean(), nullable=True),
        sa.Column(
            "automated_score", sa.Numeric(precision=5, scale=4), nullable=True
        ),
        sa.Column(
            "automated_reason", sa.String(length=200), nullable=True
        ),
        sa.Column(
            "denied_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "tool_error_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("human_passed", sa.Boolean(), nullable=True),
        sa.Column("human_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["evaluation_cases.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["evaluation_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["agent_tasks.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evaluation_result_run",
        "evaluation_results",
        ["organization_id", "run_id"],
        unique=False,
    )

    # --- Row-level security for the new tenant tables ----------------------
    op.execute(GRANT_TABLES_SQL)

    for table in TENANT_TABLES:
        for statement in _tenant_policy_statements(table):
            op.execute(statement)


def downgrade() -> None:
    """Downgrade schema."""

    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {TENANT_POLICY} ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_evaluation_result_run", table_name="evaluation_results")
    op.drop_table("evaluation_results")

    op.drop_index(
        "ix_evaluation_run_org_status", table_name="evaluation_runs"
    )
    op.drop_index(
        "ix_evaluation_run_org_created", table_name="evaluation_runs"
    )
    op.drop_table("evaluation_runs")

    op.drop_index(
        "ix_evaluation_case_set_sequence", table_name="evaluation_cases"
    )
    op.drop_table("evaluation_cases")

    op.drop_index(
        "ix_evaluation_task_set_org_created",
        table_name="evaluation_task_sets",
    )
    op.drop_table("evaluation_task_sets")

    op.drop_index("ix_agent_metric_org_day", table_name="agent_metrics")
    op.drop_table("agent_metrics")

    op.drop_column("agent_tasks", "model")
    op.drop_column("agent_tasks", "output_tokens")
    op.drop_column("agent_tasks", "input_tokens")
