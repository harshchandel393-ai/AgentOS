
import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.user import User


async def create_test_identity(db_session):
    user = User(
        full_name="Permission Registry Tester",
        email=f"permission-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    organization = Organization(
        name="AgentOS Permission Test Organization",
        slug=f"permission-test-{uuid.uuid4().hex[:10]}",
    )

    db_session.add_all([user, organization])
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role="owner",
        is_active=True,
    )
    db_session.add(membership)
    await db_session.flush()

    token = create_access_token(str(user.id))

    return user, organization, {
        "Authorization": f"Bearer {token}",
    }


async def create_member_identity(db_session, organization):
    user = User(
        full_name="Permission Member Tester",
        email=f"member-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )

    db_session.add(user)
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role="developer",
        is_active=True,
    )

    db_session.add(membership)
    await db_session.flush()

    token = create_access_token(str(user.id))

    return user, {
        "Authorization": f"Bearer {token}",
    }


async def create_agent_and_tool(db_session, user, organization):
    agent = Agent(
        organization_id=organization.id,
        created_by=user.id,
        name="Research Agent",
        agent_type="research",
    )
    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Web Search",
        tool_type="web_search",
    )

    db_session.add_all([agent, tool])
    await db_session.flush()

    return agent, tool


@pytest.mark.asyncio
async def test_create_permission_grant_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)
    agent, tool = await create_agent_and_tool(
        db_session,
        user,
        organization,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=headers,
        json={
            "agent_id": str(agent.id),
            "tool_name": tool.name,
            "action": "search",
            "resource_pattern": "public/*",
            "effect": "allow",
        },
    )

    assert response.status_code == 201
    assert response.json()["agent_id"] == str(agent.id)
    assert response.json()["organization_id"] == str(organization.id)
    assert response.json()["tool_name"] == tool.name
    assert response.json()["effect"] == "allow"
    assert response.json()["created_by"] == str(user.id)
    assert response.json()["revoked_at"] is None


@pytest.mark.asyncio
async def test_list_permission_grants(client, db_session):
    user, organization, headers = await create_test_identity(db_session)
    agent, tool = await create_agent_and_tool(
        db_session,
        user,
        organization,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=headers,
        json={
            "agent_id": str(agent.id),
            "tool_name": tool.name,
            "action": "search",
            "resource_pattern": "*",
            "effect": "allow",
        },
    )
    assert response.status_code == 201

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["tool_name"] == tool.name


@pytest.mark.asyncio
async def test_filter_permission_grants_by_agent(client, db_session):
    user, organization, headers = await create_test_identity(db_session)
    agent, tool = await create_agent_and_tool(
        db_session,
        user,
        organization,
    )

    other_agent = Agent(
        organization_id=organization.id,
        created_by=user.id,
        name="Finance Agent",
        agent_type="finance",
    )
    db_session.add(other_agent)
    await db_session.flush()

    for selected_agent in (agent, other_agent):
        response = await client.post(
            f"/api/v1/organizations/{organization.id}/permissions",
            headers=headers,
            json={
                "agent_id": str(selected_agent.id),
                "tool_name": tool.name,
                "action": "read",
                "resource_pattern": "*",
                "effect": "allow",
            },
        )
        assert response.status_code == 201

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=headers,
        params={"agent_id": str(agent.id)},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["agent_id"] == str(agent.id)


@pytest.mark.asyncio
async def test_revoke_permission_grant(client, db_session):
    user, organization, headers = await create_test_identity(db_session)
    agent, tool = await create_agent_and_tool(
        db_session,
        user,
        organization,
    )

    create_response = await client.post(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=headers,
        json={
            "agent_id": str(agent.id),
            "tool_name": tool.name,
            "action": "send",
            "resource_pattern": "mail/*",
            "effect": "require_approval",
        },
    )
    assert create_response.status_code == 201

    grant_id = create_response.json()["id"]

    response = await client.delete(
        f"/api/v1/organizations/{organization.id}/permissions/{grant_id}",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == grant_id
    assert response.json()["revoked_at"] is not None


@pytest.mark.asyncio
async def test_other_organization_access_is_denied(client, db_session):
    _, _, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Other Permission Organization",
        slug=f"other-permission-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{other_organization.id}/permissions",
        headers=headers,
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_agent_from_another_organization_is_rejected(
    client,
    db_session,
):
    user, organization, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Separate Permission Organization",
        slug=f"separate-permission-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    other_agent = Agent(
        organization_id=other_organization.id,
        created_by=user.id,
        name="External Agent",
        agent_type="research",
    )
    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Local Search",
        tool_type="web_search",
    )
    db_session.add_all([other_agent, tool])
    await db_session.flush()

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=headers,
        json={
            "agent_id": str(other_agent.id),
            "tool_name": tool.name,
            "action": "search",
            "resource_pattern": "*",
            "effect": "allow",
        },
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_unregistered_tool_is_rejected(client, db_session):
    user, organization, headers = await create_test_identity(db_session)
    agent, _ = await create_agent_and_tool(
        db_session,
        user,
        organization,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=headers,
        json={
            "agent_id": str(agent.id),
            "tool_name": "Unregistered Tool",
            "action": "execute",
            "resource_pattern": "*",
            "effect": "allow",
        },
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_missing_authentication_returns_401(client, db_session):
    _, organization, _ = await create_test_identity(db_session)

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/permissions",
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_member_cannot_create_permission_grant(client, db_session):
    owner, organization, _ = await create_test_identity(db_session)

    _, member_headers = await create_member_identity(
        db_session,
        organization,
    )

    agent, tool = await create_agent_and_tool(
        db_session,
        owner,
        organization,
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=member_headers,
        json={
            "agent_id": str(agent.id),
            "tool_name": tool.name,
            "action": "search",
            "resource_pattern": "*",
            "effect": "allow",
        },
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_member_cannot_revoke_permission_grant(client, db_session):
    owner, organization, owner_headers = await create_test_identity(
        db_session
    )

    agent, tool = await create_agent_and_tool(
        db_session,
        owner,
        organization,
    )

    create_response = await client.post(
        f"/api/v1/organizations/{organization.id}/permissions",
        headers=owner_headers,
        json={
            "agent_id": str(agent.id),
            "tool_name": tool.name,
            "action": "search",
            "resource_pattern": "*",
            "effect": "allow",
        },
    )

    assert create_response.status_code == 201

    grant_id = create_response.json()["id"]

    _, member_headers = await create_member_identity(
        db_session,
        organization,
    )

    response = await client.delete(
        f"/api/v1/organizations/{organization.id}/permissions/{grant_id}",
        headers=member_headers,
    )

    assert response.status_code == 403
