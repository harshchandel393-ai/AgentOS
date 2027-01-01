import uuid

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.approval_request import ApprovalRequest
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.user import User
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
        full_name="Rate Limit Tester",
        email=f"ratelimit-{uuid.uuid4().hex[:10]}@example.com",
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


async def setup_execution_context(db_session, *, effect="allow"):
    organization = Organization(
        name="Rate Limit Organization",
        slug=f"ratelimit-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    requester = await create_identity(db_session, organization, role="developer")
    admin = await create_identity(db_session, organization, role="admin")

    agent = Agent(
        organization_id=organization.id,
        name=f"RL Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"RL Tool {uuid.uuid4().hex[:8]}",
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
            effect=effect,
            created_by=requester.id,
        )
    )
    await db_session.flush()

    return organization, requester, admin, agent, tool


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def executions_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/executions"


def approvals_url(organization_id, approval_id):
    return (
        f"/api/v1/organizations/{organization_id}/approvals/"
        f"{approval_id}/approve"
    )


def execution_payload(agent, tool):
    return {
        "agent_id": str(agent.id),
        "tool_id": str(tool.id),
        "action": "search",
        "resource": "public-web",
        "arguments": {"query": "agentos"},
    }


# ---------------------------------------------------------------------------
# Authentication scope
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auth_endpoint_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_MAX_REQUESTS", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_WINDOW_SECONDS", 60)

    body = {"email": "nobody@example.com", "password": "Wrong-Password-2026!"}

    first = await client.post("/api/v1/auth/login", json=body)
    assert first.status_code == 401

    second = await client.post("/api/v1/auth/login", json=body)
    assert second.status_code == 429
    assert "Retry-After" in second.headers
    assert int(second.headers["Retry-After"]) >= 1


@pytest.mark.asyncio
async def test_auth_default_limit_allows_ten_then_blocks(client):
    # Exercises the real production default (10 requests / 60 seconds) with no
    # monkeypatching, so the shipped limit and Retry-After contract are covered.
    assert settings.RATE_LIMIT_AUTH_MAX_REQUESTS == 10
    assert settings.RATE_LIMIT_AUTH_WINDOW_SECONDS == 60

    body = {"email": "nobody@example.com", "password": "Wrong-Password-2026!"}

    for _ in range(settings.RATE_LIMIT_AUTH_MAX_REQUESTS):
        allowed = await client.post("/api/v1/auth/login", json=body)
        assert allowed.status_code == 401

    blocked = await client.post("/api/v1/auth/login", json=body)
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
    assert int(blocked.headers["Retry-After"]) >= 1


@pytest.mark.asyncio
async def test_rate_limiting_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_MAX_REQUESTS", 1)

    body = {"email": "nobody@example.com", "password": "Wrong-Password-2026!"}

    statuses = [
        (await client.post("/api/v1/auth/login", json=body)).status_code
        for _ in range(5)
    ]

    assert statuses == [401] * 5


# ---------------------------------------------------------------------------
# Execution scope
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_execution_creation_is_rate_limited(client, db_session, monkeypatch):
    organization, requester, _admin, agent, tool = (
        await setup_execution_context(db_session)
    )
    headers = auth_headers(requester.id)

    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_MAX_REQUESTS", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_WINDOW_SECONDS", 60)

    first = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    assert first.status_code == 200

    second = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    assert second.status_code == 429


@pytest.mark.asyncio
async def test_execution_rate_limit_is_per_user(client, db_session, monkeypatch):
    organization, requester, _admin, agent, tool = (
        await setup_execution_context(db_session)
    )
    other = await create_identity(db_session, organization, role="developer")

    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_MAX_REQUESTS", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_EXECUTION_WINDOW_SECONDS", 60)

    first_user = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )
    second_user = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(other.id),
    )

    # Each identity has its own window.
    assert first_user.status_code == 200
    assert second_user.status_code == 200

    # The first user's window is now exhausted.
    again = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )
    assert again.status_code == 429


# ---------------------------------------------------------------------------
# Approval scope
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_operations_are_rate_limited(
    client, db_session, monkeypatch
):
    organization, requester, admin, agent, tool = (
        await setup_execution_context(db_session, effect="require_approval")
    )

    created = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )
    assert created.status_code == 202

    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == uuid.UUID(created.json()["id"])
        )
    )
    assert approval is not None

    monkeypatch.setattr(settings, "RATE_LIMIT_APPROVAL_MAX_REQUESTS", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_APPROVAL_WINDOW_SECONDS", 60)

    url = approvals_url(organization.id, approval.id)
    headers = auth_headers(admin.id)

    first = await client.post(url, json={"comment": "ok"}, headers=headers)
    assert first.status_code == 200

    second = await client.post(url, json={"comment": "ok"}, headers=headers)
    assert second.status_code == 429
