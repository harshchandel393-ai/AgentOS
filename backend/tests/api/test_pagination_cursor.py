import uuid

import pytest
from pydantic import BaseModel, ConfigDict

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.user import User
from app.services.audit_service import record_audit_event
from app.services.execution_service import handlers, resolver


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    limit: int = 5


@pytest.fixture(autouse=True)
def reset_registry(monkeypatch):
    monkeypatch.setattr(handlers, "_HANDLERS", {})
    monkeypatch.setattr(resolver, "TOOL_HANDLER_MAP", {})

    async def handler(arguments):
        return {"status": "ok"}

    handlers.register_handler("search.handler", handler, SearchArguments)
    resolver.TOOL_HANDLER_MAP["search"] = "search.handler"


async def create_identity(db_session, organization, role="developer"):
    user = User(
        full_name="Pagination Tester",
        email=f"pagination-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=role,
            is_active=True,
        )
    )
    await db_session.flush()

    return user


async def setup_execution_context(db_session):
    organization = Organization(
        name="Pagination Organization",
        slug=f"pagination-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    requester = await create_identity(db_session, organization, role="developer")
    agent = Agent(
        organization_id=organization.id,
        name=f"Pag Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"Pag Tool {uuid.uuid4().hex[:8]}",
        tool_type="search",
        configuration={},
        created_by=requester.id,
    )
    db_session.add_all([agent, tool])
    await db_session.flush()

    db_session.add(
        PermissionGrant(
            organization_id=organization.id,
            agent_id=agent.id,
            tool_name=tool.name,
            action="search",
            resource_pattern="*",
            effect="allow",
            created_by=requester.id,
        )
    )
    await db_session.flush()

    return organization, requester, agent, tool


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def executions_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/executions"


def audit_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/audit-events"


def execution_payload(agent, tool):
    return {
        "agent_id": str(agent.id),
        "tool_id": str(tool.id),
        "action": "search",
        "resource": "public-web",
        "arguments": {"query": "agentos"},
    }


async def collect_via_cursor(client, url, headers, *, limit):
    """Walk every page using the X-Next-Cursor header."""

    ids: list[str] = []
    cursor = None
    pages = 0

    while True:
        params = {"limit": limit}
        if cursor is not None:
            params["cursor"] = cursor

        response = await client.get(url, params=params, headers=headers)
        assert response.status_code == 200

        ids.extend(item["id"] for item in response.json())

        cursor = response.headers.get("X-Next-Cursor")
        pages += 1
        assert pages <= 100

        if cursor is None:
            break

    return ids


# ---------------------------------------------------------------------------
# Executions
# ---------------------------------------------------------------------------


async def create_executions(client, db_session, count):
    organization, requester, agent, tool = await setup_execution_context(
        db_session
    )
    headers = auth_headers(requester.id)

    for _ in range(count):
        response = await client.post(
            executions_url(organization.id),
            json=execution_payload(agent, tool),
            headers=headers,
        )
        assert response.status_code == 200

    return organization, requester, headers


@pytest.mark.asyncio
async def test_execution_cursor_pagination_has_no_duplicates_or_skips(
    client, db_session
):
    organization, _requester, headers = await create_executions(
        client, db_session, 5
    )
    url = executions_url(organization.id)

    full = await client.get(url, params={"limit": 200}, headers=headers)
    full_order = [item["id"] for item in full.json()]
    assert len(full_order) == 5

    paged = await collect_via_cursor(client, url, headers, limit=2)

    assert paged == full_order
    assert len(paged) == len(set(paged)) == 5


@pytest.mark.asyncio
async def test_execution_next_cursor_absent_on_last_page(client, db_session):
    organization, _requester, headers = await create_executions(
        client, db_session, 2
    )
    url = executions_url(organization.id)

    response = await client.get(url, params={"limit": 5}, headers=headers)

    assert response.status_code == 200
    assert len(response.json()) == 2
    assert "X-Next-Cursor" not in response.headers


@pytest.mark.asyncio
async def test_execution_cursor_is_deterministic(client, db_session):
    organization, _requester, headers = await create_executions(
        client, db_session, 4
    )
    url = executions_url(organization.id)

    first_page = await client.get(
        url, params={"limit": 2}, headers=headers
    )
    cursor = first_page.headers["X-Next-Cursor"]

    page_a = await client.get(
        url, params={"limit": 2, "cursor": cursor}, headers=headers
    )
    page_b = await client.get(
        url, params={"limit": 2, "cursor": cursor}, headers=headers
    )

    assert page_a.json() == page_b.json()


@pytest.mark.asyncio
async def test_execution_invalid_cursor_returns_422(client, db_session):
    organization, _requester, headers = await create_executions(
        client, db_session, 1
    )

    response = await client.get(
        executions_url(organization.id),
        params={"cursor": "not-a-valid-cursor"},
        headers=headers,
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Audit events
# ---------------------------------------------------------------------------


async def create_audit_events(db_session, count):
    organization = Organization(
        name="Audit Pagination Organization",
        slug=f"audit-pagination-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    admin = await create_identity(db_session, organization, role="admin")

    for _ in range(count):
        await record_audit_event(
            db_session,
            organization_id=organization.id,
            actor_id=admin.id,
            event_type="agent.created",
            target_type="agent",
            target_id=str(uuid.uuid4()),
            outcome="success",
            metadata={"action": "create"},
        )

    await db_session.flush()

    return organization, admin


@pytest.mark.asyncio
async def test_audit_cursor_pagination_has_no_duplicates_or_skips(
    client, db_session
):
    organization, admin = await create_audit_events(db_session, 5)
    url = audit_url(organization.id)
    headers = auth_headers(admin.id)

    full = await client.get(url, params={"limit": 200}, headers=headers)
    full_order = [item["id"] for item in full.json()]
    assert len(full_order) == 5

    paged = await collect_via_cursor(client, url, headers, limit=2)

    assert paged == full_order
    assert len(paged) == len(set(paged)) == 5


@pytest.mark.asyncio
async def test_audit_invalid_cursor_returns_422(client, db_session):
    organization, admin = await create_audit_events(db_session, 1)

    response = await client.get(
        audit_url(organization.id),
        params={"cursor": "%%%invalid%%%"},
        headers=auth_headers(admin.id),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_audit_cursor_is_organization_scoped(client, db_session):
    organization, admin = await create_audit_events(db_session, 3)

    other_organization = Organization(
        name="Other Audit Pagination Org",
        slug=f"other-audit-pagination-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()
    other_admin = await create_identity(db_session, other_organization, "admin")

    response = await client.get(
        audit_url(other_organization.id),
        headers=auth_headers(other_admin.id),
    )

    assert response.status_code == 200
    assert response.json() == []

    own = await client.get(
        audit_url(organization.id),
        headers=auth_headers(admin.id),
    )
    assert len(own.json()) == 3
