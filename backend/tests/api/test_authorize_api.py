import uuid

import pytest
from sqlalchemy import func, select

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.approval_request import ApprovalRequest
from app.models.audit_event import AuditEvent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.policy import Policy
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User


async def create_identity(db_session, organization, role="developer"):
    user = User(
        full_name="Authorize API Tester",
        email=f"authorize-api-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role=role,
        is_active=True,
    )
    db_session.add(membership)
    await db_session.flush()

    return user


async def setup_context(db_session, *, effect="allow"):
    organization = Organization(
        name="Authorize API Organization",
        slug=f"authorize-api-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    requester = await create_identity(db_session, organization, role="developer")
    agent = Agent(
        organization_id=organization.id,
        name=f"Authorize Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"Authorize Tool {uuid.uuid4().hex[:8]}",
        tool_type="search",
        configuration={},
        created_by=requester.id,
    )
    db_session.add_all([agent, tool])
    await db_session.flush()

    grant = PermissionGrant(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_name=tool.name,
        action="search",
        resource_pattern="*",
        effect=effect,
        created_by=requester.id,
    )
    db_session.add(grant)
    await db_session.flush()

    return organization, requester, agent, tool


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def authorize_payload(agent, tool, **overrides):
    payload = {
        "agent_id": str(agent.id),
        "tool_id": str(tool.id),
        "action": "search",
        "resource": "public-web",
        "arguments": {"query": "agentos"},
    }
    payload.update(overrides)
    return payload


def authorize_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/authorize"


async def _count(db_session, model, organization_id):
    return await db_session.scalar(
        select(func.count())
        .select_from(model)
        .where(model.organization_id == organization_id)
    )


@pytest.mark.asyncio
async def test_authorize_allow_returns_200_and_persists_nothing(
    client, db_session
):
    organization, requester, agent, tool = await setup_context(db_session)

    response = await client.post(
        authorize_url(organization.id),
        json=authorize_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "allow"
    assert body["dry_run"] is True
    assert body["reason"] == "grant"
    assert body["agent_id"] == str(agent.id)
    assert body["tool_id"] == str(tool.id)
    # The dry run must not echo raw arguments.
    assert "arguments" not in body

    # Nothing was executed, requested for approval, or audited.
    assert await _count(db_session, ToolExecution, organization.id) == 0
    assert await _count(db_session, ApprovalRequest, organization.id) == 0
    assert await _count(db_session, AuditEvent, organization.id) == 0


@pytest.mark.asyncio
async def test_authorize_default_deny_returns_200(client, db_session):
    organization = Organization(
        name="Authorize Deny Org",
        slug=f"authorize-deny-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    requester = await create_identity(db_session, organization, role="developer")
    agent = Agent(
        organization_id=organization.id,
        name=f"Deny Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"Deny Tool {uuid.uuid4().hex[:8]}",
        tool_type="search",
        configuration={},
        created_by=requester.id,
    )
    db_session.add_all([agent, tool])
    await db_session.flush()

    response = await client.post(
        authorize_url(organization.id),
        json=authorize_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "deny"
    assert body["reason"] == "no_matching_grant"
    assert body["rule_id"] is None


@pytest.mark.asyncio
async def test_authorize_require_approval_returns_200(client, db_session):
    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )

    response = await client.post(
        authorize_url(organization.id),
        json=authorize_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    assert response.json()["decision"] == "require_approval"


@pytest.mark.asyncio
async def test_authorize_policy_rule_tightens_and_reports_rule_id(
    client, db_session
):
    organization, requester, agent, tool = await setup_context(db_session)

    policy = Policy(
        organization_id=organization.id,
        name="Deny public web",
        effect="deny",
        tool_pattern="*",
        resource_pattern="public-*",
        priority=10,
        conditions=[],
        is_active=True,
        created_by=requester.id,
    )
    db_session.add(policy)
    await db_session.flush()

    response = await client.post(
        authorize_url(organization.id),
        json=authorize_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "deny"
    assert body["reason"] == "policy_rule"
    assert body["rule_id"] == str(policy.id)


@pytest.mark.asyncio
async def test_authorize_unknown_agent_returns_404(client, db_session):
    organization, requester, agent, tool = await setup_context(db_session)

    response = await client.post(
        authorize_url(organization.id),
        json=authorize_payload(
            agent,
            tool,
            agent_id=str(uuid.uuid4()),
        ),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_authorize_rejects_unknown_fields(client, db_session):
    organization, requester, agent, tool = await setup_context(db_session)

    response = await client.post(
        authorize_url(organization.id),
        json=authorize_payload(agent, tool, unexpected="x"),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_authorize_requires_organization_membership(
    client, db_session
):
    organization, _requester, agent, tool = await setup_context(db_session)

    outsider = await create_identity(db_session, organization, role="developer")
    outsider_membership = await db_session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.user_id == outsider.id
        )
    )
    outsider_membership.is_active = False
    await db_session.flush()

    response = await client.post(
        authorize_url(organization.id),
        json=authorize_payload(agent, tool),
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404
