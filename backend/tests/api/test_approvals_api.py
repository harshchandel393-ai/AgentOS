import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.approval_service import create_approval_request


async def create_identity(db_session, organization, role="developer"):
    user = User(
        full_name="Approval API Tester",
        email=f"approval-api-{uuid.uuid4().hex[:10]}@example.com",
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


async def create_test_approval(db_session, requester_role="developer"):
    organization = Organization(
        name="Approval API Organization",
        slug=f"approval-api-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    requester = await create_identity(
        db_session,
        organization,
        role=requester_role,
    )
    reviewer = await create_identity(
        db_session,
        organization,
        role="admin",
    )

    agent = Agent(
        organization_id=organization.id,
        name=f"API Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"API Tool {uuid.uuid4().hex[:8]}",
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
        status="awaiting_approval",
        input_hash="a" * 64,
    )
    db_session.add(execution)
    await db_session.flush()

    approval = await create_approval_request(
        db_session,
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=requester.id,
    )

    return organization, requester, reviewer, approval


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_list_approvals_success(client, db_session):
    organization, requester, _, approval = await create_test_approval(
        db_session
    )

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/approvals",
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == str(approval.id)


@pytest.mark.asyncio
async def test_list_approvals_filters_by_status(client, db_session):
    organization, requester, _, _ = await create_test_approval(db_session)

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/approvals",
        params={"status": "approved"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_get_approval_details_success(client, db_session):
    organization, requester, _, approval = await create_test_approval(
        db_session
    )

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}",
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(approval.id)
    assert response.json()["status"] == "pending"


@pytest.mark.asyncio
async def test_get_unknown_approval_returns_404(client, db_session):
    organization, requester, _, _ = await create_test_approval(db_session)

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/approvals/{uuid.uuid4()}",
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_member_cannot_approve_request(client, db_session):
    organization, requester, _, approval = await create_test_approval(
        db_session
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/approve",
        json={"comment": "Looks good"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == (
        "Your organization role does not permit this action."
    )


@pytest.mark.asyncio
async def test_admin_can_approve_request(client, db_session):
    organization, _, reviewer, approval = await create_test_approval(
        db_session
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/approve",
        json={"comment": "Approved after review"},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["reviewed_by"] == str(reviewer.id)
    assert response.json()["review_comment"] == "Approved after review"

    await db_session.refresh(approval)
    assert approval.status == "approved"

    execution = await db_session.scalar(
        select(ToolExecution).where(
            ToolExecution.id == approval.execution_id
        )
    )
    assert execution is not None
    assert execution.status == "awaiting_approval"


@pytest.mark.asyncio
async def test_admin_can_reject_request(client, db_session):
    organization, _, reviewer, approval = await create_test_approval(
        db_session
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/reject",
        json={"comment": "Not authorized"},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"

    await db_session.refresh(approval)
    assert approval.status == "rejected"

    execution = await db_session.scalar(
        select(ToolExecution).where(
            ToolExecution.id == approval.execution_id
        )
    )
    assert execution is not None
    assert execution.status == "blocked"
    assert execution.error_code == "approval_rejected"


@pytest.mark.asyncio
async def test_requester_cannot_approve_own_request(client, db_session):
    organization, requester, _, approval = await create_test_approval(
        db_session,
        requester_role="owner",
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/approve",
        json={"comment": "Self approval attempt"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == (
        "You cannot review your own approval request."
    )


@pytest.mark.asyncio
async def test_reviewing_already_approved_request_returns_409(
    client,
    db_session,
):
    organization, _, reviewer, approval = await create_test_approval(
        db_session
    )

    first_response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/approve",
        json={},
        headers=auth_headers(reviewer.id),
    )
    assert first_response.status_code == 200

    second_response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/approve",
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert second_response.status_code == 409


@pytest.mark.asyncio
async def test_approval_endpoints_require_authentication(client, db_session):
    organization, _, _, approval = await create_test_approval(db_session)

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/approvals"
    )

    assert response.status_code == 401

    detail_response = await client.get(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}"
    )

    assert detail_response.status_code == 401


@pytest.mark.asyncio
async def test_admin_can_revoke_pending_request(client, db_session):
    organization, _, reviewer, approval = await create_test_approval(
        db_session
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/revoke",
        json={"comment": "Revoked before use"},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "revoked"
    assert response.json()["review_comment"] == "Revoked before use"

    await db_session.refresh(approval)
    assert approval.status == "revoked"

    execution = await db_session.scalar(
        select(ToolExecution).where(
            ToolExecution.id == approval.execution_id
        )
    )
    assert execution is not None
    assert execution.status == "blocked"
    assert execution.error_code == "approval_revoked"


@pytest.mark.asyncio
async def test_member_cannot_revoke_request(client, db_session):
    organization, requester, _, approval = await create_test_approval(
        db_session
    )

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/revoke",
        json={},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_revoking_consumed_request_returns_409(client, db_session):
    organization, _, reviewer, approval = await create_test_approval(
        db_session
    )
    approval.status = "consumed"
    approval.consumed_at = datetime.now(UTC)
    await db_session.flush()

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{approval.id}/revoke",
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_revoke_unknown_approval_returns_404(client, db_session):
    organization, _, reviewer, _ = await create_test_approval(db_session)

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/approvals/{uuid.uuid4()}/revoke",
        json={},
        headers=auth_headers(reviewer.id),
    )

    assert response.status_code == 404
