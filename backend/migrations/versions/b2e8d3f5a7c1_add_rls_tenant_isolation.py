"""add row-level security tenant isolation

Revision ID: b2e8d3f5a7c1
Revises: a1f7c2e4b9d6
Create Date: 2026-12-31 15:00:00.000000

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b2e8d3f5a7c1'
down_revision: str | Sequence[str] | None = 'a1f7c2e4b9d6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The application connects as this role. It is deliberately *not* the table
# owner and has no BYPASSRLS, so PostgreSQL row-level security is enforced for
# every query it issues (Blueprint §8.3).
APP_ROLE = "agentos_app"

TENANT_POLICY = "tenant_isolation"

# Tables that carry the ``organization_id`` tenant key. Each gets the strict
# tenant policy: a row is visible and writable only while ``app.org_id``
# matches its ``organization_id``. When ``app.org_id`` is unset the setting is
# NULL, so every comparison is false and the policy fails closed.
TENANT_TABLES: tuple[str, ...] = (
    "agents",
    "tools",
    "permission_grants",
    "policies",
    "approval_requests",
    "tool_executions",
    "audit_events",
    "conversations",
    "conversation_messages",
    "agent_tasks",
    "agent_task_tool_calls",
)

# Every entry is a single SQL statement: asyncpg rejects more than one command
# per prepared statement.
CREATE_APP_ROLE_SQL = f"""
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        CREATE ROLE {APP_ROLE}
            LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;
"""

GRANT_STATEMENTS: tuple[str, ...] = (
    f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}",
    (
        "GRANT SELECT, INSERT, UPDATE, DELETE "
        f"ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
    ),
    f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}",
    (
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    ),
    (
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}"
    ),
)

# audit_events is append-only. Even though the application role is granted
# INSERT/SELECT above, it must never be able to rewrite history (Blueprint
# §8.3).
REVOKE_AUDIT_STATEMENTS: tuple[str, ...] = (
    f"REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM {APP_ROLE}",
)

# Login and membership lookup happen before an organization is known, so the
# following tables get narrow, explicitly scoped policies instead of the
# tenant policy (Blueprint §8.3).
AUTH_POLICY_STATEMENTS: dict[str, tuple[str, ...]] = {
    "users": (
        "ALTER TABLE users ENABLE ROW LEVEL SECURITY",
        "CREATE POLICY users_lookup ON users FOR SELECT USING (true)",
        "CREATE POLICY users_insert ON users FOR INSERT WITH CHECK (true)",
        (
            "CREATE POLICY users_update ON users FOR UPDATE "
            "USING (true) WITH CHECK (true)"
        ),
    ),
    "organizations": (
        "ALTER TABLE organizations ENABLE ROW LEVEL SECURITY",
        (
            "CREATE POLICY organizations_lookup ON organizations FOR SELECT "
            "USING (true)"
        ),
        (
            "CREATE POLICY organizations_insert ON organizations FOR INSERT "
            "WITH CHECK (true)"
        ),
        (
            "CREATE POLICY organizations_update ON organizations FOR UPDATE "
            "USING (true) WITH CHECK (true)"
        ),
    ),
    # Membership rows are readable either when no tenant context is set
    # (login and organization discovery) or when the row belongs to the active
    # organization. Writes always require an active matching tenant context.
    "organization_memberships": (
        "ALTER TABLE organization_memberships ENABLE ROW LEVEL SECURITY",
        (
            "CREATE POLICY membership_lookup ON organization_memberships "
            "FOR SELECT USING ("
            "current_setting('app.org_id', true) IS NULL "
            "OR organization_id = current_setting('app.org_id', true)::uuid)"
        ),
        (
            "CREATE POLICY membership_insert ON organization_memberships "
            "FOR INSERT WITH CHECK (organization_id = "
            "current_setting('app.org_id', true)::uuid)"
        ),
        (
            "CREATE POLICY membership_update ON organization_memberships "
            "FOR UPDATE USING (organization_id = "
            "current_setting('app.org_id', true)::uuid) WITH CHECK "
            "(organization_id = current_setting('app.org_id', true)::uuid)"
        ),
        (
            "CREATE POLICY membership_delete ON organization_memberships "
            "FOR DELETE USING (organization_id = "
            "current_setting('app.org_id', true)::uuid)"
        ),
    ),
}

DROP_ROLE_SQL = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}';
        EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}';
        EXECUTE 'REVOKE ALL ON SCHEMA public FROM {APP_ROLE}';
        EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public '
                'REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES '
                'FROM {APP_ROLE}';
        EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public '
                'REVOKE USAGE, SELECT ON SEQUENCES FROM {APP_ROLE}';
        EXECUTE 'DROP OWNED BY {APP_ROLE}';
        EXECUTE 'DROP ROLE {APP_ROLE}';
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
    op.execute(CREATE_APP_ROLE_SQL)

    for statement in GRANT_STATEMENTS:
        op.execute(statement)

    for statement in REVOKE_AUDIT_STATEMENTS:
        op.execute(statement)

    for table in TENANT_TABLES:
        for statement in _tenant_policy_statements(table):
            op.execute(statement)

    for statements in AUTH_POLICY_STATEMENTS.values():
        for statement in statements:
            op.execute(statement)


def downgrade() -> None:
    """Downgrade schema."""
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {TENANT_POLICY} ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    for table, statements in AUTH_POLICY_STATEMENTS.items():
        for statement in statements:
            if statement.startswith("CREATE POLICY "):
                policy_name = statement.split()[2]
                op.execute(f"DROP POLICY IF EXISTS {policy_name} ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.execute(DROP_ROLE_SQL)
