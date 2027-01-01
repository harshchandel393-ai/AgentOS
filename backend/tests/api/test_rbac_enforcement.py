"""Endpoint-level enforcement of the organization role matrix (Blueprint §6.2).

Every protected dashboard endpoint is guarded centrally by
:func:`app.core.dependencies.require_capability`. These tests exercise the
matrix through the real HTTP surface to prove that each role can perform
exactly the operations its capabilities permit, and that no role receives
implicit access merely by being authenticated.

Capabilities are mapped to representative endpoints:

* ``VIEW``                 -> ``GET  /agents``
* ``EDIT_REGISTRY``        -> ``POST /agents``
* ``RUN_AGENTS``           -> ``POST /authorize`` (execution simulator)
* ``EDIT_GRANTS_POLICIES`` -> ``POST /policies``
* ``DECIDE_APPROVALS``     -> ``POST /approvals/{id}/approve``
* ``MANAGE_MEMBERS``       -> ``POST /members``
"""

import uuid
from types import SimpleNamespace

import pytest

from app.core.rbac import (
    ROLE_ADMIN,
    ROLE_APPROVER,
    ROLE_DEVELOPER,
    ROLE_OWNER,
    ROLE_VIEWER,
)
from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.user import User

ALL_ROLE_NAMES = [ROLE_OWNER, ROLE_ADMIN, ROLE_APPROVER, ROLE_DEVELOPER, ROLE_VIEWER]


async def create_user(db_session, *, organization=None, role=None, is_active=True):
    user = User(
        full_name="RBAC Enforcement Tester",
        email=f"rbac-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    membership = None

    if organization is not None:
        membership = OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=role,
            is_active=is_active,
        )
        db_session.add(membership)
        await db_session.flush()

    return user, membership


async def setup_organization(db_session):
    organization = Organization(
        name="RBAC Enforcement Organization",
        slug=f"rbac-enforcement-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    actors = {}
    for role in ALL_ROLE_NAMES:
        user, _ = await create_user(
            db_session, organization=organization, role=role
        )
        actors[role] = user

    inactive_developer, _ = await create_user(
        db_session, organization=organization, role=ROLE_DEVELOPER, is_active=False
    )
    outsider, _ = await create_user(db_session)
    invitee, _ = await create_user(db_session)

    agent = Agent(
        organization_id=organization.id,
        name=f"RBAC Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=actors[ROLE_OWNER].id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"RBAC Tool {uuid.uuid4().hex[:8]}",
        tool_type="search",
        configuration={},
        created_by=actors[ROLE_OWNER].id,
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
            created_by=actors[ROLE_OWNER].id,
        )
    )
    await db_session.flush()

    return SimpleNamespace(
        organization=organization,
        actors=actors,
        inactive_developer=inactive_developer,
        outsider=outsider,
        invitee=invitee,
        agent=agent,
        tool=tool,
    )


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def agent_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/agents"


def authorize_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/authorize"


def policies_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/policies"


def members_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/members"


def approve_url(organization_id, approval_id):
    return (
        f"/api/v1/organizations/{organization_id}"
        f"/approvals/{approval_id}/approve"
    )


def agent_payload():
    return {"name": f"RBAC New Agent {uuid.uuid4().hex[:8]}", "agent_type": "custom"}


def authorize_payload(ctx):
    return {
        "agent_id": str(ctx.agent.id),
        "tool_id": str(ctx.tool.id),
        "action": "search",
        "resource": "public-web",
        "arguments": {"query": "agentos"},
    }


def policy_payload():
    return {
        "name": f"RBAC Policy {uuid.uuid4().hex[:8]}",
        "effect": "deny",
        "tool_pattern": "email",
        "resource_pattern": "sensitive/*",
        "priority": 50,
    }


# ---------------------------------------------------------------------------
# VIEW — every role may read; nobody is denied
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ALL_ROLE_NAMES)
async def test_view_capability_allows_every_role(client, db_session, role):
    ctx = await setup_organization(db_session)

    response = await client.get(
        agent_url(ctx.organization.id),
        headers=auth_headers(ctx.actors[role].id),
    )

    assert response.status_code == 200


# ---------------------------------------------------------------------------
# EDIT_REGISTRY — owner/admin/developer only
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ROLE_OWNER, 201),
        (ROLE_ADMIN, 201),
        (ROLE_DEVELOPER, 201),
        (ROLE_APPROVER, 403),
        (ROLE_VIEWER, 403),
    ],
)
async def test_edit_registry_capability_matrix(client, db_session, role, expected):
    ctx = await setup_organization(db_session)

    response = await client.post(
        agent_url(ctx.organization.id),
        json=agent_payload(),
        headers=auth_headers(ctx.actors[role].id),
    )

    assert response.status_code == expected


# ---------------------------------------------------------------------------
# RUN_AGENTS — owner/admin/developer only
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ROLE_OWNER, 200),
        (ROLE_ADMIN, 200),
        (ROLE_DEVELOPER, 200),
        (ROLE_APPROVER, 403),
        (ROLE_VIEWER, 403),
    ],
)
async def test_run_agents_capability_matrix(client, db_session, role, expected):
    ctx = await setup_organization(db_session)

    response = await client.post(
        authorize_url(ctx.organization.id),
        json=authorize_payload(ctx),
        headers=auth_headers(ctx.actors[role].id),
    )

    assert response.status_code == expected


# ---------------------------------------------------------------------------
# EDIT_GRANTS_POLICIES — owner/admin only
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ROLE_OWNER, 201),
        (ROLE_ADMIN, 201),
        (ROLE_APPROVER, 403),
        (ROLE_DEVELOPER, 403),
        (ROLE_VIEWER, 403),
    ],
)
async def test_edit_grants_policies_capability_matrix(
    client, db_session, role, expected
):
    ctx = await setup_organization(db_session)

    response = await client.post(
        policies_url(ctx.organization.id),
        json=policy_payload(),
        headers=auth_headers(ctx.actors[role].id),
    )

    assert response.status_code == expected


# ---------------------------------------------------------------------------
# DECIDE_APPROVALS — owner/admin/approver only
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ROLE_OWNER, 404),  # capability passes; approval does not exist
        (ROLE_ADMIN, 404),
        (ROLE_APPROVER, 404),
        (ROLE_DEVELOPER, 403),
        (ROLE_VIEWER, 403),
    ],
)
async def test_decide_approvals_capability_matrix(client, db_session, role, expected):
    ctx = await setup_organization(db_session)

    response = await client.post(
        approve_url(ctx.organization.id, uuid.uuid4()),
        json={},
        headers=auth_headers(ctx.actors[role].id),
    )

    assert response.status_code == expected


# ---------------------------------------------------------------------------
# MANAGE_MEMBERS — owner/admin only
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ROLE_OWNER, 201),
        (ROLE_ADMIN, 201),
        (ROLE_APPROVER, 403),
        (ROLE_DEVELOPER, 403),
        (ROLE_VIEWER, 403),
    ],
)
async def test_manage_members_capability_matrix(client, db_session, role, expected):
    ctx = await setup_organization(db_session)
    invitee, _ = await create_user(db_session)

    response = await client.post(
        members_url(ctx.organization.id),
        json={"email": invitee.email, "role": ROLE_VIEWER},
        headers=auth_headers(ctx.actors[role].id),
    )

    assert response.status_code == expected


# ---------------------------------------------------------------------------
# Named role scenarios
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_viewer_is_read_only(client, db_session):
    ctx = await setup_organization(db_session)
    headers = auth_headers(ctx.actors[ROLE_VIEWER].id)

    # Reads succeed ...
    assert (
        await client.get(agent_url(ctx.organization.id), headers=headers)
    ).status_code == 200

    # ... every mutation / execution is refused.
    assert (
        await client.post(
            agent_url(ctx.organization.id),
            json=agent_payload(),
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            authorize_url(ctx.organization.id),
            json=authorize_payload(ctx),
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            policies_url(ctx.organization.id),
            json=policy_payload(),
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            approve_url(ctx.organization.id, uuid.uuid4()),
            json={},
            headers=headers,
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_developer_can_build_but_cannot_govern(client, db_session):
    ctx = await setup_organization(db_session)
    headers = auth_headers(ctx.actors[ROLE_DEVELOPER].id)

    # Developer may register agents and run tools.
    assert (
        await client.post(
            agent_url(ctx.organization.id),
            json=agent_payload(),
            headers=headers,
        )
    ).status_code == 201
    assert (
        await client.post(
            authorize_url(ctx.organization.id),
            json=authorize_payload(ctx),
            headers=headers,
        )
    ).status_code == 200

    # But may not edit grants/policies, decide approvals or manage members.
    assert (
        await client.post(
            policies_url(ctx.organization.id),
            json=policy_payload(),
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            approve_url(ctx.organization.id, uuid.uuid4()),
            json={},
            headers=headers,
        )
    ).status_code == 403
    invitee, _ = await create_user(db_session)
    assert (
        await client.post(
            members_url(ctx.organization.id),
            json={"email": invitee.email, "role": ROLE_VIEWER},
            headers=headers,
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_approver_decides_only(client, db_session):
    ctx = await setup_organization(db_session)
    headers = auth_headers(ctx.actors[ROLE_APPROVER].id)

    # An approver cannot run agents or edit the registry.
    assert (
        await client.post(
            agent_url(ctx.organization.id),
            json=agent_payload(),
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            authorize_url(ctx.organization.id),
            json=authorize_payload(ctx),
            headers=headers,
        )
    ).status_code == 403

    # But does reach the approval decision path (404: it does not exist),
    # which proves the DECIDE_APPROVALS capability is granted. This call is
    # last because a not-found decision rolls the request transaction back.
    assert (
        await client.post(
            approve_url(ctx.organization.id, uuid.uuid4()),
            json={},
            headers=headers,
        )
    ).status_code == 404


# ---------------------------------------------------------------------------
# Membership state and isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inactive_membership_is_denied(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.get(
        agent_url(ctx.organization.id),
        headers=auth_headers(ctx.inactive_developer.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_non_member_is_denied(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.get(
        agent_url(ctx.organization.id),
        headers=auth_headers(ctx.outsider.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_cross_organization_access_is_denied(client, db_session):
    ctx = await setup_organization(db_session)

    other_organization = Organization(
        name="RBAC Other Organization",
        slug=f"rbac-other-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    response = await client.get(
        agent_url(other_organization.id),
        headers=auth_headers(ctx.actors[ROLE_OWNER].id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_protected_operations_require_authentication(client, db_session):
    ctx = await setup_organization(db_session)

    assert (await client.get(agent_url(ctx.organization.id))).status_code == 401
    assert (
        await client.post(
            agent_url(ctx.organization.id),
            json=agent_payload(),
        )
    ).status_code == 401
