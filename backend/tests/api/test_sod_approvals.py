"""Separation-of-duties tests for approval decisions (Blueprint §6.2).

These tests drive the real HTTP surface. An approval decision must be denied
**server-side** when the caller is the execution requester, the tool-call
initiator, an inactive or removed membership, an unauthorized role, or a
member of another organization. A frontend control can never be trusted to
enforce this.

Every test commits its fixtures before issuing a request so that a denial
(which rolls the request transaction back) cannot discard the scenario.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.agent_task import AgentTask
from app.models.agent_task_tool_call import AgentTaskToolCall
from app.models.conversation import Conversation
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.approval_service import create_approval_request

SELF_DENIED = "You cannot review your own approval request."
TOOL_CALL_DENIED = "You cannot review a tool call you initiated."
CAPABILITY_DENIED = "Your organization role does not permit this action."


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


async def make_user(db_session):
    user = User(
        full_name="SoD Tester",
        email=f"sod-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def add_membership(db_session, organization, user, role, is_active=True):
    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role=role,
        is_active=is_active,
    )
    db_session.add(membership)
    await db_session.flush()
    return membership


async def make_organization(db_session, name="SoD Organization"):
    organization = Organization(
        name=name,
        slug=f"sod-org-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    return organization


async def make_execution(
    db_session,
    organization,
    requester,
    status="awaiting_approval",
):
    agent = Agent(
        organization_id=organization.id,
        name=f"SoD Agent {uuid.uuid4().hex[:8]}",
        agent_type="custom",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"SoD Tool {uuid.uuid4().hex[:8]}",
        tool_type="email",
        configuration={},
        created_by=requester.id,
    )
    db_session.add_all([agent, tool])
    await db_session.flush()

    execution = ToolExecution(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=requester.id,
        action="email.send",
        resource="customer/123",
        permission_decision="require_approval",
        permission_reason="Sensitive action",
        status=status,
        input_hash="a" * 64,
    )
    db_session.add(execution)
    await db_session.flush()
    return agent, tool, execution


async def link_tool_call(
    db_session,
    organization,
    agent,
    tool,
    initiator,
    execution,
):
    """Create the runtime task + tool call that an approval authorizes."""

    conversation = Conversation(
        organization_id=organization.id,
        agent_id=agent.id,
        created_by=initiator.id,
        title="SoD conversation",
    )
    db_session.add(conversation)
    await db_session.flush()

    task = AgentTask(
        organization_id=organization.id,
        conversation_id=conversation.id,
        agent_id=agent.id,
        created_by=initiator.id,
        instruction="Send the quarterly report.",
        status="awaiting_approval",
    )
    db_session.add(task)
    await db_session.flush()

    tool_call = AgentTaskToolCall(
        organization_id=organization.id,
        task_id=task.id,
        execution_id=execution.id,
        tool_id=tool.id,
        tool_name=tool.name,
        sequence=1,
        status="awaiting_approval",
    )
    db_session.add(tool_call)
    await db_session.flush()
    return task, tool_call


def approve_url(organization_id, approval_id):
    return (
        f"/api/v1/organizations/{organization_id}"
        f"/approvals/{approval_id}/approve"
    )


def reject_url(organization_id, approval_id):
    return (
        f"/api/v1/organizations/{organization_id}"
        f"/approvals/{approval_id}/reject"
    )


async def build_approval(
    db_session,
    *,
    requester_role="owner",
    reviewer_role="admin",
):
    """Build org + requester + a separate authorized reviewer + approval."""

    organization = await make_organization(db_session)
    requester = await make_user(db_session)
    await add_membership(db_session, organization, requester, requester_role)

    reviewer = await make_user(db_session)
    await add_membership(db_session, organization, reviewer, reviewer_role)

    _, _, execution = await make_execution(db_session, organization, requester)
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )
    await db_session.commit()

    return organization, requester, reviewer, approval, execution


# ---------------------------------------------------------------------------
# Requester self-decision is denied (rules 1 and 2)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_requester_cannot_approve_own_execution(client, db_session):
    organization, requester, _, approval, _ = await build_approval(
        db_session,
        requester_role="owner",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={"comment": "Self approval"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == SELF_DENIED


@pytest.mark.asyncio
async def test_requester_cannot_reject_own_execution(client, db_session):
    organization, requester, _, approval, _ = await build_approval(
        db_session,
        requester_role="owner",
    )

    response = await client.post(
        reject_url(organization.id, approval.id),
        json={"comment": "Self rejection"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == SELF_DENIED


@pytest.mark.asyncio
async def test_admin_requester_cannot_approve_own_execution(
    client,
    db_session,
):
    """An admin cannot bypass SoD merely because of their higher role."""

    organization, requester, _, approval, _ = await build_approval(
        db_session,
        requester_role="admin",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == SELF_DENIED


@pytest.mark.asyncio
async def test_approver_requester_cannot_approve_own_execution(
    client,
    db_session,
):
    organization, requester, _, approval, _ = await build_approval(
        db_session,
        requester_role="approver",
        reviewer_role="owner",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == SELF_DENIED


# ---------------------------------------------------------------------------
# Positive: a different authorized decision-maker is allowed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_different_admin_can_approve(client, db_session):
    organization, _, reviewer, approval, _ = await build_approval(
        db_session,
        requester_role="developer",
        reviewer_role="admin",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={"comment": "Reviewed and approved."},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["reviewed_by"] == str(reviewer.id)


@pytest.mark.asyncio
async def test_different_approver_role_can_approve(client, db_session):
    organization, _, reviewer, approval, _ = await build_approval(
        db_session,
        requester_role="developer",
        reviewer_role="approver",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_owner_can_approve_another_users_execution(client, db_session):
    organization, _, reviewer, approval, _ = await build_approval(
        db_session,
        requester_role="developer",
        reviewer_role="owner",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"


# ---------------------------------------------------------------------------
# Unauthorized roles cannot decide (rules 3, 9)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_viewer_cannot_approve(client, db_session):
    organization, _, reviewer, approval, _ = await build_approval(
        db_session,
        requester_role="developer",
        reviewer_role="viewer",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == CAPABILITY_DENIED


@pytest.mark.asyncio
async def test_developer_cannot_approve(client, db_session):
    organization, _, reviewer, approval, _ = await build_approval(
        db_session,
        requester_role="viewer",
        reviewer_role="developer",
    )

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == CAPABILITY_DENIED


# ---------------------------------------------------------------------------
# Inactive / removed / non-member access (rule 5)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inactive_membership_cannot_approve(client, db_session):
    organization, _, _, approval, _ = await build_approval(
        db_session,
        requester_role="owner",
        reviewer_role="admin",
    )
    suspended = await make_user(db_session)
    await add_membership(
        db_session,
        organization,
        suspended,
        "admin",
        is_active=False,
    )
    await db_session.commit()

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(suspended.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_non_member_cannot_approve(client, db_session):
    organization, _, _, approval, _ = await build_approval(db_session)
    outsider = await make_user(db_session)
    await db_session.commit()

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_removed_member_cannot_approve(client, db_session):
    organization, _, reviewer, approval, _ = await build_approval(
        db_session,
        reviewer_role="admin",
    )
    # Remove the reviewer's membership after the approval exists.
    membership = await db_session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization.id,
            OrganizationMembership.user_id == reviewer.id,
        )
    )
    assert membership is not None
    await db_session.delete(membership)
    await db_session.commit()

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Cross-organization isolation (rule 4)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cross_organization_approval_is_denied(client, db_session):
    org_a, _, _, approval_a, _ = await build_approval(db_session)

    # A second, independent organization and a member of it.
    org_b = await make_organization(db_session, name="Other SoD Organization")
    outsider = await make_user(db_session)
    await add_membership(db_session, org_b, outsider, "owner")
    await db_session.commit()

    # The outsider cannot see org A's approval list...
    listing = await client.get(
        f"/api/v1/organizations/{org_a.id}/approvals",
        headers=auth_headers(outsider.id),
    )
    assert listing.status_code == 404

    # ...and cannot decide on it, with no resource leak in the body.
    response = await client.post(
        approve_url(org_a.id, approval_a.id),
        json={},
        headers=auth_headers(outsider.id),
    )
    assert response.status_code == 404
    assert str(approval_a.id) not in response.text


@pytest.mark.asyncio
async def test_reviewer_cannot_decide_approval_from_another_organization(
    client,
    db_session,
):
    """A member of org A cannot decide an approval that belongs to org B."""

    _, _, reviewer_a, _, _ = await build_approval(db_session)

    # org B with its own approval.
    org_b = await make_organization(db_session, name="Victim Organization")
    requester_b = await make_user(db_session)
    await add_membership(db_session, org_b, requester_b, "developer")
    _, _, execution_b = await make_execution(db_session, org_b, requester_b)
    approval_b = await create_approval_request(
        db_session,
        organization_id=org_b.id,
        execution_id=execution_b.id,
        requested_by=requester_b.id,
    )
    await db_session.commit()

    # reviewer_a is an authorized reviewer of org A but a stranger to org B.
    response = await client.post(
        approve_url(org_b.id, approval_b.id),
        json={},
        headers=auth_headers(reviewer_a.id),
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Tool-call initiator cannot decide the same tool call (rule 2)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tool_call_initiator_cannot_approve(client, db_session):
    organization = await make_organization(db_session)
    requester = await make_user(db_session)
    await add_membership(db_session, organization, requester, "developer")

    initiator = await make_user(db_session)
    await add_membership(db_session, organization, initiator, "approver")

    agent, tool, execution = await make_execution(
        db_session,
        organization,
        requester,
    )
    _, tool_call = await link_tool_call(
        db_session,
        organization,
        agent,
        tool,
        initiator,
        execution,
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
        tool_call_id=tool_call.id,
    )
    await db_session.commit()

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(initiator.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == TOOL_CALL_DENIED


@pytest.mark.asyncio
async def test_unrelated_reviewer_can_approve_tool_call(client, db_session):
    organization = await make_organization(db_session)
    requester = await make_user(db_session)
    await add_membership(db_session, organization, requester, "developer")

    initiator = await make_user(db_session)
    await add_membership(db_session, organization, initiator, "developer")

    reviewer = await make_user(db_session)
    await add_membership(db_session, organization, reviewer, "admin")

    agent, tool, execution = await make_execution(
        db_session,
        organization,
        requester,
    )
    _, tool_call = await link_tool_call(
        db_session,
        organization,
        agent,
        tool,
        initiator,
        execution,
    )
    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
        tool_call_id=tool_call.id,
    )
    await db_session.commit()

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["tool_call_id"] == str(tool_call.id)


# ---------------------------------------------------------------------------
# Existing protections remain intact (rule 8)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_expired_approval_cannot_be_approved(client, db_session):
    organization, _, reviewer, approval, execution = await build_approval(
        db_session,
        requester_role="developer",
        reviewer_role="admin",
    )
    approval.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.commit()

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "expired"

    refreshed = await db_session.get(ToolExecution, execution.id)
    assert refreshed is not None
    assert refreshed.status == "blocked"
    assert refreshed.error_code == "approval_expired"


@pytest.mark.asyncio
async def test_consumed_approval_cannot_be_approved(client, db_session):
    organization, _, reviewer, approval, _ = await build_approval(
        db_session,
        requester_role="developer",
        reviewer_role="admin",
    )
    approval.status = "consumed"
    approval.consumed_at = datetime.now(UTC)
    await db_session.commit()

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_revocation_still_works(client, db_session):
    organization, _, reviewer, approval, execution = await build_approval(
        db_session,
        requester_role="developer",
        reviewer_role="admin",
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}"
        f"/approvals/{approval.id}/revoke",
        json={"comment": "No longer required."},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "revoked"

    refreshed = await db_session.get(ToolExecution, execution.id)
    assert refreshed is not None
    assert refreshed.status == "blocked"
    assert refreshed.error_code == "approval_revoked"


@pytest.mark.asyncio
async def test_requester_denied_after_another_approver_decides(
    client,
    db_session,
):
    """SoD is not bypassable by racing a legitimate decision."""

    organization, requester, reviewer, approval, _ = await build_approval(
        db_session,
        requester_role="owner",
        reviewer_role="admin",
    )

    first = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(reviewer.id),
    )
    assert first.status_code == 200
    assert first.json()["status"] == "approved"

    # The requester still cannot touch the (now approved) request.
    self_attempt = await client.post(
        approve_url(organization.id, approval.id),
        json={},
        headers=auth_headers(requester.id),
    )
    assert self_attempt.status_code == 403
    assert self_attempt.json()["error"]["message"] == SELF_DENIED


@pytest.mark.asyncio
async def test_decision_requires_authentication(client, db_session):
    organization, _, _, approval, _ = await build_approval(db_session)

    response = await client.post(
        approve_url(organization.id, approval.id),
        json={},
    )

    assert response.status_code == 401
