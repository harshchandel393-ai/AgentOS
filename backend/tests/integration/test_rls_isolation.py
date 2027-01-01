"""Row-level-security tenant-isolation tests (Blueprint §8.3, Phase 3).

These tests connect as the non-owner ``agentos_app`` role (via ``SET LOCAL
ROLE``) rather than as the table owner, so the ``tenant_isolation`` policies
are actually evaluated. The owner role bypasses row-level security, which is
why the rest of the suite is unaffected.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.core.database import set_organization_context
from app.core.security import hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.user import User

APP_ROLE = "agentos_app"

SET_ROLE_SQL = text(f"SET LOCAL ROLE {APP_ROLE}")
SET_ORG_SQL = text("SELECT set_config('app.org_id', :org, true)")

TENANT_TABLES = (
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

INSERT_AGENT_SQL = text(
    "INSERT INTO agents (id, organization_id, created_by, name, agent_type, "
    "status, created_at, updated_at) VALUES (:id, :organization_id, "
    ":created_by, :name, 'custom', 'active', now(), now())"
)


async def _seed_two_tenants(db_session):
    """Create a user and two organizations, each owning one agent."""

    user = User(
        full_name="RLS Tester",
        email=f"rls-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    organization_a = Organization(
        name="RLS Organization A",
        slug=f"rls-a-{uuid.uuid4().hex[:10]}",
    )
    organization_b = Organization(
        name="RLS Organization B",
        slug=f"rls-b-{uuid.uuid4().hex[:10]}",
    )
    db_session.add_all([organization_a, organization_b])
    await db_session.flush()

    agent_a = Agent(
        organization_id=organization_a.id,
        created_by=user.id,
        name="Agent A",
        agent_type="custom",
    )
    agent_b = Agent(
        organization_id=organization_b.id,
        created_by=user.id,
        name="Agent B",
        agent_type="custom",
    )
    db_session.add_all([agent_a, agent_b])
    await db_session.flush()

    return user, organization_a, organization_b, agent_a, agent_b


@pytest.mark.asyncio
async def test_rls_hides_rows_from_other_organization(db_session):
    _, organization_a, _, agent_a, _ = await _seed_two_tenants(db_session)

    await db_session.execute(SET_ROLE_SQL)
    await db_session.execute(SET_ORG_SQL, {"org": str(organization_a.id)})

    visible = (
        await db_session.execute(text("SELECT id FROM agents"))
    ).scalars().all()

    assert visible == [agent_a.id]


@pytest.mark.asyncio
async def test_rls_without_org_context_returns_no_rows(db_session):
    await _seed_two_tenants(db_session)

    await db_session.execute(SET_ROLE_SQL)

    count = await db_session.scalar(text("SELECT count(*) FROM agents"))

    assert count == 0


@pytest.mark.asyncio
async def test_rls_blocks_insert_into_other_organization(db_session):
    user, organization_a, organization_b, _, _ = await _seed_two_tenants(
        db_session
    )

    await db_session.execute(SET_ROLE_SQL)
    await db_session.execute(SET_ORG_SQL, {"org": str(organization_a.id)})

    with pytest.raises(DBAPIError):
        await db_session.execute(
            INSERT_AGENT_SQL,
            {
                "id": uuid.uuid4(),
                "organization_id": str(organization_b.id),
                "created_by": str(user.id),
                "name": "Cross Tenant Agent",
            },
        )

    await db_session.rollback()


@pytest.mark.asyncio
async def test_rls_allows_insert_into_active_organization(db_session):
    user, organization_a, _, _, _ = await _seed_two_tenants(db_session)

    await db_session.execute(SET_ROLE_SQL)
    await db_session.execute(SET_ORG_SQL, {"org": str(organization_a.id)})

    await db_session.execute(
        INSERT_AGENT_SQL,
        {
            "id": uuid.uuid4(),
            "organization_id": str(organization_a.id),
            "created_by": str(user.id),
            "name": "Own Tenant Agent",
        },
    )

    count = await db_session.scalar(text("SELECT count(*) FROM agents"))

    assert count == 2


@pytest.mark.asyncio
async def test_app_role_has_no_bypassrls_and_is_not_owner(db_session):
    attributes = (
        await db_session.execute(
            text(
                "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                "FROM pg_roles WHERE rolname = :role"
            ),
            {"role": APP_ROLE},
        )
    ).one()

    assert attributes.rolsuper is False
    assert attributes.rolbypassrls is False
    assert attributes.rolcreatedb is False
    assert attributes.rolcreaterole is False

    owner = await db_session.scalar(
        text(
            "SELECT tableowner FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename = 'agents'"
        )
    )

    assert owner != APP_ROLE


@pytest.mark.asyncio
async def test_all_tenant_tables_enforce_rls(db_session):
    for table in TENANT_TABLES:
        rls_enabled = await db_session.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE relname = :table"),
            {"table": table},
        )
        assert rls_enabled is True, table

        policy_count = await db_session.scalar(
            text(
                "SELECT count(*) FROM pg_policies "
                "WHERE schemaname = 'public' AND tablename = :table "
                "AND policyname = 'tenant_isolation'"
            ),
            {"table": table},
        )
        assert policy_count == 1, table


@pytest.mark.asyncio
async def test_app_role_cannot_mutate_audit_events(db_session):
    can_select = await db_session.scalar(
        text(
            "SELECT has_table_privilege(:role, 'audit_events', 'SELECT')"
        ),
        {"role": APP_ROLE},
    )
    can_insert = await db_session.scalar(
        text(
            "SELECT has_table_privilege(:role, 'audit_events', 'INSERT')"
        ),
        {"role": APP_ROLE},
    )
    can_update = await db_session.scalar(
        text(
            "SELECT has_table_privilege(:role, 'audit_events', 'UPDATE')"
        ),
        {"role": APP_ROLE},
    )
    can_delete = await db_session.scalar(
        text(
            "SELECT has_table_privilege(:role, 'audit_events', 'DELETE')"
        ),
        {"role": APP_ROLE},
    )

    assert can_select is True
    assert can_insert is True
    assert can_update is False
    assert can_delete is False


@pytest.mark.asyncio
async def test_app_role_update_on_audit_events_is_rejected(db_session):
    await db_session.execute(SET_ROLE_SQL)

    with pytest.raises(DBAPIError):
        await db_session.execute(
            text("UPDATE audit_events SET event_type = event_type")
        )

    await db_session.rollback()


@pytest.mark.asyncio
async def test_set_organization_context_binds_app_org_id(db_session, monkeypatch):
    monkeypatch.setattr(settings, "RLS_ENABLED", True)
    organization_id = uuid.uuid4()

    await set_organization_context(db_session, organization_id)

    value = await db_session.scalar(
        text("SELECT current_setting('app.org_id', true)")
    )

    assert value == str(organization_id)


@pytest.mark.asyncio
async def test_set_organization_context_is_noop_when_disabled(db_session):
    assert settings.RLS_ENABLED is False

    await set_organization_context(db_session, uuid.uuid4())

    value = await db_session.scalar(
        text("SELECT current_setting('app.org_id', true)")
    )

    assert value is None
