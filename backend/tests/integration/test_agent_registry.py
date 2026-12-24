import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User


async def create_test_identity(db_session):
    user = User(
        full_name="Agent Registry Tester",
        email=f"agent-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    organization = Organization(
        name="AgentOS Test Organization",
        slug=f"agentos-test-{uuid.uuid4().hex[:10]}",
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


@pytest.mark.asyncio
async def test_create_agent_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/agents",
        headers=headers,
        json={
            "name": "Research Assistant",
            "description": "Performs controlled research.",
            "agent_type": "research",
        },
    )

    assert response.status_code == 201
    assert response.json()["name"] == "Research Assistant"
    assert response.json()["agent_type"] == "research"
    assert response.json()["organization_id"] == str(organization.id)
    assert response.json()["created_by"] == str(user.id)


@pytest.mark.asyncio
async def test_list_agents_returns_organization_agents(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    db_session.add(
        Agent(
            organization_id=organization.id,
            created_by=user.id,
            name="Finance Assistant",
            agent_type="finance",
        )
    )
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/agents",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["name"] == "Finance Assistant"


@pytest.mark.asyncio
async def test_get_agent_details_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    agent = Agent(
        organization_id=organization.id,
        created_by=user.id,
        name="Email Assistant",
        agent_type="email",
    )
    db_session.add(agent)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/agents/{agent.id}",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(agent.id)


@pytest.mark.asyncio
async def test_update_agent_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    agent = Agent(
        organization_id=organization.id,
        created_by=user.id,
        name="Old Agent Name",
        agent_type="research",
    )
    db_session.add(agent)
    await db_session.flush()

    response = await client.patch(
        f"/api/v1/organizations/{organization.id}/agents/{agent.id}",
        headers=headers,
        json={
            "name": "Updated Agent Name",
            "status": "disabled",
        },
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Updated Agent Name"
    assert response.json()["status"] == "disabled"


@pytest.mark.asyncio
async def test_duplicate_agent_name_returns_409(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    payload = {
        "name": "Duplicate Agent",
        "agent_type": "research",
    }
    url = f"/api/v1/organizations/{organization.id}/agents"

    first_response = await client.post(
        url,
        headers=headers,
        json=payload,
    )
    second_response = await client.post(
        url,
        headers=headers,
        json=payload,
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 409


@pytest.mark.asyncio
async def test_other_organization_access_is_denied(client, db_session):
    _, _, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Other Organization",
        slug=f"other-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{other_organization.id}/agents",
        headers=headers,
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_missing_authentication_returns_401(client, db_session):
    _, organization, _ = await create_test_identity(db_session)

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/agents",
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_agent_from_another_organization_is_hidden(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Separate Organization",
        slug=f"separate-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    agent = Agent(
        organization_id=other_organization.id,
        created_by=user.id,
        name="Private Agent",
        agent_type="custom",
    )
    db_session.add(agent)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/agents/{agent.id}",
        headers=headers,
    )

    assert response.status_code == 404
