import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.approval_request import ApprovalRequest
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.approval_service import review_approval_request
from app.services.execution_service import handlers, resolver


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    limit: int = 5


@pytest.fixture(autouse=True)
def reset_registry(monkeypatch):
    monkeypatch.setattr(handlers, "_HANDLERS", {})
    monkeypatch.setattr(resolver, "TOOL_HANDLER_MAP", {})


def register_handler(call_log):
    async def handler(arguments):
        call_log.append(arguments)
        return {"status": "ok"}

    handlers.register_handler("search.handler", handler, SearchArguments)
    resolver.TOOL_HANDLER_MAP["search"] = "search.handler"


async def create_identity(db_session, organization, role="developer"):
    user = User(
        full_name="Execution API Tester",
        email=f"execution-api-{uuid.uuid4().hex[:10]}@example.com",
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
        name="Execution API Organization",
        slug=f"execution-api-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    requester = await create_identity(db_session, organization, role="developer")
    agent = Agent(
        organization_id=organization.id,
        name=f"API Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"API Tool {uuid.uuid4().hex[:8]}",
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


def execution_payload(agent, tool, **overrides):
    payload = {
        "agent_id": str(agent.id),
        "tool_id": str(tool.id),
        "action": "search",
        "resource": "public-web",
        "arguments": {"query": "agentos"},
    }
    payload.update(overrides)
    return payload


def executions_url(organization_id, *suffix):
    base = f"/api/v1/organizations/{organization_id}/executions"
    if suffix:
        base = f"{base}/{'/'.join(str(part) for part in suffix)}"
    return base


@pytest.mark.asyncio
async def test_successful_execution_returns_200(client, db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)

    response = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["permission_decision"] == "allow"
    assert call_log == [{"query": "agentos", "limit": 5}]
    # The response must never echo raw arguments.
    assert "arguments" not in body


@pytest.mark.asyncio
async def test_denied_execution_returns_403(client, db_session):
    call_log = []
    register_handler(call_log)

    organization = Organization(
        name="Denied Org",
        slug=f"denied-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    requester = await create_identity(db_session, organization, role="developer")
    agent = Agent(
        organization_id=organization.id,
        name=f"Denied Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=requester.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"Denied Tool {uuid.uuid4().hex[:8]}",
        tool_type="search",
        configuration={},
        created_by=requester.id,
    )
    db_session.add_all([agent, tool])
    await db_session.flush()

    response = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403
    assert response.json()["status"] == "blocked"
    assert response.json()["permission_decision"] == "deny"
    assert call_log == []


@pytest.mark.asyncio
async def test_approval_required_returns_202(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )

    response = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 202
    assert response.json()["status"] == "awaiting_approval"

    execution_id = response.json()["id"]
    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == uuid.UUID(execution_id)
        )
    )
    assert approval is not None
    assert approval.status == "pending"


@pytest.mark.asyncio
async def test_invalid_resources_return_404(client, db_session):
    register_handler([])

    organization, requester, agent, _tool = await setup_context(db_session)

    response = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, _tool, tool_id=str(uuid.uuid4())),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_idempotency_conflict_returns_409(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    headers = auth_headers(requester.id)

    first = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool, idempotency_key="api-req-1"),
        headers=headers,
    )
    assert first.status_code == 200

    second = await client.post(
        executions_url(organization.id),
        json=execution_payload(
            agent,
            tool,
            idempotency_key="api-req-1",
            arguments={"query": "different"},
        ),
        headers=headers,
    )
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_duplicate_idempotent_request_returns_existing(client, db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(db_session)
    headers = auth_headers(requester.id)
    payload = execution_payload(agent, tool, idempotency_key="api-dup-1")

    first = await client.post(
        executions_url(organization.id),
        json=payload,
        headers=headers,
    )
    assert first.status_code == 200

    second = await client.post(
        executions_url(organization.id),
        json=payload,
        headers=headers,
    )

    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["status"] == "succeeded"
    # The handler must not run twice for the same idempotency key.
    assert len(call_log) == 1


@pytest.mark.asyncio
async def test_execution_endpoint_requires_authentication(client, db_session):
    register_handler([])

    organization, _requester, agent, tool = await setup_context(db_session)

    response = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_non_member_cannot_execute(client, db_session):
    register_handler([])

    organization, _requester, agent, tool = await setup_context(db_session)
    outsider_organization = Organization(
        name="Outsider Org",
        slug=f"outsider-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(outsider_organization)
    await db_session.flush()
    outsider = await create_identity(
        db_session,
        outsider_organization,
        role="developer",
    )

    response = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_execution_status(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    headers = auth_headers(requester.id)

    created = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    execution_id = created.json()["id"]

    response = await client.get(
        executions_url(organization.id, execution_id),
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == execution_id
    assert response.json()["status"] == "succeeded"


@pytest.mark.asyncio
async def test_get_unknown_execution_returns_404(client, db_session):
    register_handler([])

    organization, requester, _agent, _tool = await setup_context(db_session)

    response = await client.get(
        executions_url(organization.id, uuid.uuid4()),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_continue_approved_execution_succeeds(client, db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )
    reviewer = await create_identity(db_session, organization, role="admin")
    headers = auth_headers(requester.id)

    created = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    assert created.status_code == 202
    execution_id = created.json()["id"]

    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == uuid.UUID(execution_id)
        )
    )
    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    response = await client.post(
        executions_url(organization.id, execution_id, "continue"),
        json={"arguments": {"query": "agentos"}},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert call_log == [{"query": "agentos", "limit": 5}]


async def approve_execution(db_session, organization, execution_id, reviewer):
    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.execution_id == uuid.UUID(execution_id)
        )
    )
    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )
    return approval


@pytest.mark.asyncio
async def test_continue_unknown_execution_returns_404(client, db_session):
    register_handler([])

    organization, requester, _agent, _tool = await setup_context(db_session)

    response = await client.post(
        executions_url(organization.id, uuid.uuid4(), "continue"),
        json={"arguments": {"query": "agentos"}},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_continue_requires_membership(client, db_session):
    register_handler([])

    organization, _requester, _agent, _tool = await setup_context(
        db_session,
        effect="require_approval",
    )
    outsider_organization = Organization(
        name="Outsider Continue Org",
        slug=f"outsider-continue-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(outsider_organization)
    await db_session.flush()
    outsider = await create_identity(db_session, outsider_organization)

    response = await client.post(
        executions_url(organization.id, uuid.uuid4(), "continue"),
        json={"arguments": {"query": "agentos"}},
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_continue_twice_returns_409(client, db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )
    reviewer = await create_identity(db_session, organization, role="admin")
    headers = auth_headers(requester.id)

    created = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    execution_id = created.json()["id"]
    await approve_execution(db_session, organization, execution_id, reviewer)

    first = await client.post(
        executions_url(organization.id, execution_id, "continue"),
        json={"arguments": {"query": "agentos"}},
        headers=headers,
    )
    assert first.status_code == 200

    second = await client.post(
        executions_url(organization.id, execution_id, "continue"),
        json={"arguments": {"query": "agentos"}},
        headers=headers,
    )

    assert second.status_code == 409
    # Replay must never re-run the trusted handler.
    assert len(call_log) == 1


@pytest.mark.asyncio
async def test_continue_with_mismatched_arguments_returns_409(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )
    reviewer = await create_identity(db_session, organization, role="admin")
    headers = auth_headers(requester.id)

    created = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    execution_id = created.json()["id"]
    await approve_execution(db_session, organization, execution_id, reviewer)

    response = await client.post(
        executions_url(organization.id, execution_id, "continue"),
        json={"arguments": {"query": "tampered"}},
        headers=headers,
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_continue_blocked_execution_returns_403(client, db_session):
    call_log = []
    register_handler(call_log)

    organization, requester, agent, tool = await setup_context(
        db_session,
        effect="require_approval",
    )
    reviewer = await create_identity(db_session, organization, role="admin")
    headers = auth_headers(requester.id)

    created = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    execution_id = created.json()["id"]
    await approve_execution(db_session, organization, execution_id, reviewer)

    # Permission is tightened to DENY before the approved execution resumes.
    grant = await db_session.scalar(
        select(PermissionGrant).where(
            PermissionGrant.organization_id == organization.id
        )
    )
    grant.effect = "deny"
    await db_session.flush()

    response = await client.post(
        executions_url(organization.id, execution_id, "continue"),
        json={"arguments": {"query": "agentos"}},
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json()["status"] == "blocked"
    assert call_log == []


@pytest.mark.asyncio
async def test_failed_execution_does_not_leak_internals(client, db_session):
    async def failing_handler(arguments):
        raise RuntimeError("super-secret-internal-detail")

    handlers.register_handler("search.handler", failing_handler, SearchArguments)
    resolver.TOOL_HANDLER_MAP["search"] = "search.handler"

    organization, requester, agent, tool = await setup_context(db_session)

    response = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert body["error_message"] == "The trusted tool handler failed."
    # Raw arguments, tool output, and internal exception text must not leak.
    assert "super-secret-internal-detail" not in response.text
    assert "arguments" not in body
    assert "result" not in body


# ---------------------------------------------------------------------------
# Execution management: listing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_executions_returns_organization_executions(
    client, db_session
):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    headers = auth_headers(requester.id)

    for _ in range(2):
        created = await client.post(
            executions_url(organization.id),
            json=execution_payload(agent, tool),
            headers=headers,
        )
        assert created.status_code == 200

    response = await client.get(
        executions_url(organization.id),
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 2
    for item in body:
        assert item["organization_id"] == str(organization.id)
        assert item["status"] == "succeeded"
        # Sensitive fields must never be serialized.
        assert "arguments" not in item
        assert "result" not in item


@pytest.mark.asyncio
async def test_list_executions_filters_by_status(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    headers = auth_headers(requester.id)

    created = await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )
    execution_id = created.json()["id"]

    succeeded = await client.get(
        executions_url(organization.id),
        params={"status": "succeeded"},
        headers=headers,
    )
    assert succeeded.status_code == 200
    assert [item["id"] for item in succeeded.json()] == [execution_id]

    blocked = await client.get(
        executions_url(organization.id),
        params={"status": "blocked"},
        headers=headers,
    )
    assert blocked.status_code == 200
    assert blocked.json() == []


@pytest.mark.asyncio
async def test_list_executions_filters_by_agent_and_tool(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    headers = auth_headers(requester.id)

    await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=headers,
    )

    by_agent = await client.get(
        executions_url(organization.id),
        params={"agent_id": str(agent.id)},
        headers=headers,
    )
    assert len(by_agent.json()) == 1

    by_other_agent = await client.get(
        executions_url(organization.id),
        params={"agent_id": str(uuid.uuid4())},
        headers=headers,
    )
    assert by_other_agent.json() == []

    by_tool = await client.get(
        executions_url(organization.id),
        params={"tool_id": str(tool.id)},
        headers=headers,
    )
    assert len(by_tool.json()) == 1


@pytest.mark.asyncio
async def test_list_executions_pagination_is_stable(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    headers = auth_headers(requester.id)

    created_ids = []
    for _ in range(3):
        created = await client.post(
            executions_url(organization.id),
            json=execution_payload(agent, tool),
            headers=headers,
        )
        created_ids.append(created.json()["id"])

    first_page = await client.get(
        executions_url(organization.id),
        params={"limit": 2, "offset": 0},
        headers=headers,
    )
    second_page = await client.get(
        executions_url(organization.id),
        params={"limit": 2, "offset": 2},
        headers=headers,
    )

    first_ids = [item["id"] for item in first_page.json()]
    second_ids = [item["id"] for item in second_page.json()]

    assert len(first_ids) == 2
    assert len(second_ids) == 1
    assert set(first_ids + second_ids) == set(created_ids)
    # Deterministic descending order by created_at then id.
    assert first_ids + second_ids == sorted(created_ids, reverse=True)


@pytest.mark.asyncio
async def test_list_executions_is_organization_scoped(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    await client.post(
        executions_url(organization.id),
        json=execution_payload(agent, tool),
        headers=auth_headers(requester.id),
    )

    other_organization = Organization(
        name="Other Listing Org",
        slug=f"other-listing-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()
    outsider = await create_identity(db_session, other_organization)

    response = await client.get(
        executions_url(other_organization.id),
        headers=auth_headers(outsider.id),
    )

    # A member of another organization must never see these executions.
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_list_executions_requires_authentication(client, db_session):
    register_handler([])

    organization, _requester, _agent, _tool = await setup_context(db_session)

    response = await client.get(executions_url(organization.id))

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Execution management: stale execution recovery
# ---------------------------------------------------------------------------


async def create_running_execution(
    db_session,
    organization,
    agent,
    tool,
    user,
    *,
    started_at,
):
    execution = ToolExecution(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=user.id,
        action="search",
        resource="public-web",
        permission_decision="allow",
        permission_reason="grant",
        status="running",
        input_hash="a" * 64,
        started_at=started_at,
    )
    db_session.add(execution)
    await db_session.flush()

    return execution


@pytest.mark.asyncio
async def test_recover_stale_executions_requires_admin(client, db_session):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    await create_running_execution(
        db_session,
        organization,
        agent,
        tool,
        requester,
        started_at=datetime.now(UTC) - timedelta(hours=1),
    )

    response = await client.post(
        executions_url(organization.id, "recover-stale"),
        params={"older_than_seconds": 60},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_recover_stale_executions_fails_hung_executions(
    client, db_session
):
    register_handler([])

    organization, requester, agent, tool = await setup_context(db_session)
    admin = await create_identity(db_session, organization, role="admin")

    stale = await create_running_execution(
        db_session,
        organization,
        agent,
        tool,
        requester,
        started_at=datetime.now(UTC) - timedelta(hours=1),
    )
    fresh = await create_running_execution(
        db_session,
        organization,
        agent,
        tool,
        requester,
        started_at=datetime.now(UTC),
    )

    response = await client.post(
        executions_url(organization.id, "recover-stale"),
        params={"older_than_seconds": 60},
        headers=auth_headers(admin.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["recovered_count"] == 1
    recovered = body["executions"][0]
    assert recovered["id"] == str(stale.id)
    assert recovered["status"] == "failed"
    assert recovered["error_code"] == "execution_timeout"

    await db_session.refresh(stale)
    await db_session.refresh(fresh)
    assert stale.status == "failed"
    assert stale.completed_at is not None
    # A recent running execution must be left untouched.
    assert fresh.status == "running"
