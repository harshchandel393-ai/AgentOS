"""API tests for the organization-scoped analytics endpoints."""

import uuid
from datetime import UTC, datetime

import pytest

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.agent_task import AgentTask
from app.models.conversation import Conversation
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User


async def create_identity(db, organization, role="viewer"):
    user = User(
        full_name=f"Analytics {role}",
        email=f"analytics-{role}-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db.add(user)
    await db.flush()

    db.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=role,
            is_active=True,
        )
    )
    await db.flush()
    return user


async def setup_org(db):
    organization = Organization(
        name="Analytics API Org",
        slug=f"analytics-api-{uuid.uuid4().hex[:10]}",
    )
    db.add(organization)
    await db.flush()
    return organization


async def seed_activity(db, organization, user):
    agent = Agent(
        organization_id=organization.id,
        name=f"API Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        status="active",
        created_by=user.id,
    )
    db.add(agent)
    await db.flush()

    tool = Tool(
        organization_id=organization.id,
        name=f"API Tool {uuid.uuid4().hex[:8]}",
        tool_type="calculator",
        configuration={},
        status="active",
        created_by=user.id,
    )
    db.add(tool)
    await db.flush()

    conversation = Conversation(
        organization_id=organization.id,
        agent_id=agent.id,
        created_by=user.id,
        status="active",
    )
    db.add(conversation)
    await db.flush()

    db.add(
        AgentTask(
            organization_id=organization.id,
            conversation_id=conversation.id,
            agent_id=agent.id,
            created_by=user.id,
            instruction="run",
            status="succeeded",
            input_tokens=120,
            output_tokens=30,
            model="gpt-test",
        )
    )
    db.add(
        AgentTask(
            organization_id=organization.id,
            conversation_id=conversation.id,
            agent_id=agent.id,
            created_by=user.id,
            instruction="run",
            status="failed",
        )
    )
    db.add(
        ToolExecution(
            organization_id=organization.id,
            agent_id=agent.id,
            tool_id=tool.id,
            requested_by=user.id,
            action="execute",
            resource="*",
            permission_decision="allow",
            permission_reason="test",
            status="succeeded",
            input_hash="b" * 64,
        )
    )
    db.add(
        ToolExecution(
            organization_id=organization.id,
            agent_id=agent.id,
            tool_id=tool.id,
            requested_by=user.id,
            action="execute",
            resource="*",
            permission_decision="deny",
            permission_reason="test",
            status="blocked",
            input_hash="c" * 64,
        )
    )
    await db.flush()

    return agent


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def analytics_url(organization_id, *suffix):
    base = f"/api/v1/organizations/{organization_id}/analytics"
    if suffix:
        base = f"{base}/{'/'.join(str(part) for part in suffix)}"
    return base


@pytest.mark.asyncio
async def test_analytics_requires_authentication(client, db_session):
    organization = await setup_org(db_session)

    response = await client.get(analytics_url(organization.id))

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_analytics_requires_membership(client, db_session):
    organization = await setup_org(db_session)
    outsider_org = await setup_org(db_session)
    outsider = await create_identity(db_session, outsider_org, role="admin")

    response = await client.get(
        analytics_url(organization.id),
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_empty_organization_returns_empty_summary(client, db_session):
    organization = await setup_org(db_session)
    viewer = await create_identity(db_session, organization, role="viewer")

    response = await client.get(
        analytics_url(organization.id),
        headers=auth_headers(viewer.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total_executions"] == 0
    assert body["success_rate"] is None
    assert body["runs_by_status"] == {}
    assert body["decisions_by_effect"] == {}
    assert body["tokens"] == {"input": 0, "output": 0, "available": False}
    assert body["cost"] is None
    assert body["agents"] == []
    assert body["tools"] == []
    assert body["trends"] == []


@pytest.mark.asyncio
async def test_summary_matches_seeded_activity(client, db_session):
    organization = await setup_org(db_session)
    viewer = await create_identity(db_session, organization, role="viewer")
    await seed_activity(db_session, organization, viewer)

    response = await client.get(
        analytics_url(organization.id),
        headers=auth_headers(viewer.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total_executions"] == 2
    assert body["succeeded"] == 1
    assert body["denied"] == 1
    assert body["runs_by_status"] == {"succeeded": 1, "failed": 1}
    assert body["tokens"] == {"input": 120, "output": 30, "available": True}
    assert len(body["agents"]) == 1
    assert len(body["tools"]) == 1


@pytest.mark.asyncio
async def test_invalid_date_range_returns_422(client, db_session):
    organization = await setup_org(db_session)
    viewer = await create_identity(db_session, organization, role="viewer")

    response = await client.get(
        analytics_url(organization.id),
        params={"from": "2026-03-10", "to": "2026-03-01"},
        headers=auth_headers(viewer.id),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_agent_metrics_listing_is_empty_before_rebuild(
    client, db_session
):
    organization = await setup_org(db_session)
    viewer = await create_identity(db_session, organization, role="viewer")
    await seed_activity(db_session, organization, viewer)

    response = await client.get(
        analytics_url(organization.id, "agent-metrics"),
        headers=auth_headers(viewer.id),
    )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_rebuild_agent_metrics_requires_admin(client, db_session):
    organization = await setup_org(db_session)
    viewer = await create_identity(db_session, organization, role="viewer")

    response = await client.post(
        analytics_url(organization.id, "agent-metrics", "rebuild"),
        params={"day": "2026-04-01"},
        headers=auth_headers(viewer.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_rebuild_agent_metrics_as_admin(client, db_session):
    organization = await setup_org(db_session)
    admin = await create_identity(db_session, organization, role="admin")
    agent = await seed_activity(db_session, organization, admin)

    day = datetime.now(UTC).date()

    response = await client.post(
        analytics_url(organization.id, "agent-metrics", "rebuild"),
        params={"day": day.isoformat()},
        headers=auth_headers(admin.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["agent_id"] == str(agent.id)
    assert body[0]["runs"] == 2
    assert body[0]["failures"] == 1
    assert body[0]["denials"] == 1
    assert body[0]["estimated_cost"] is None
