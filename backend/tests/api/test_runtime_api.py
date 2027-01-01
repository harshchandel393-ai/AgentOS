"""API tests for the agent runtime endpoints.

Conversations and tasks are exercised through the real HTTP surface against
the real backend (auth, membership, permission, policy, approval, execution
gateway and audit). Only the AI provider is a deterministic test double, so
no credentials or network access are required.
"""

import json
import uuid

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.ai import AIResponse, TokenUsage, registry
from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.approval_request import ApprovalRequest
from app.models.conversation import Conversation
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.models.user import User
from app.services.approval_service import review_approval_request
from app.services.execution_service import handlers, resolver


class EchoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class FakeProvider:
    """Deterministic provider used by the API tests."""

    name = "fake"

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    async def generate(
        self,
        *,
        system_instruction,
        prompt,
        response_schema=None,
        max_output_tokens=None,
    ):
        self.calls.append({"prompt": prompt, "response_schema": response_schema})

        if not self._responses:
            raise AssertionError("FakeProvider ran out of responses")

        item = self._responses.pop(0)

        if isinstance(item, Exception):
            raise item

        if item is None:
            return AIResponse(
                text="(no plan)",
                model="fake-model",
                provider="fake",
                usage=TokenUsage(),
                structured=None,
            )

        return AIResponse(
            text=json.dumps(item),
            model="fake-model",
            provider="fake",
            usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            structured=item,
        )


def final_plan(response="done"):
    return {"type": "final", "response": response}


def tool_plan(tool, **arguments):
    return {"type": "tool_call", "tool": tool, "arguments": arguments}


@pytest.fixture(autouse=True)
def isolate_provider_and_registry(monkeypatch):
    """Isolate the provider override and the handler registry per test."""

    monkeypatch.setattr(handlers, "_HANDLERS", dict(handlers._HANDLERS))
    monkeypatch.setattr(
        resolver, "TOOL_HANDLER_MAP", dict(resolver.TOOL_HANDLER_MAP)
    )
    registry.reset_provider()
    try:
        yield
    finally:
        registry.reset_provider()


async def create_identity(db, organization, role="developer"):
    user = User(
        full_name="Runtime API Tester",
        email=f"runtime-api-{uuid.uuid4().hex[:10]}@example.com",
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


async def setup_context(db, *, effect=None, with_tool=True, agent_status="active"):
    organization = Organization(
        name="Runtime API Organization",
        slug=f"runtime-api-{uuid.uuid4().hex[:10]}",
    )
    db.add(organization)
    await db.flush()

    requester = await create_identity(db, organization)
    agent = Agent(
        organization_id=organization.id,
        name=f"API Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        status=agent_status,
        created_by=requester.id,
    )
    db.add(agent)
    await db.flush()

    tool = None
    if with_tool:
        tool = Tool(
            organization_id=organization.id,
            name=f"API Tool {uuid.uuid4().hex[:8]}",
            tool_type="calculator",
            configuration={},
            status="active",
            created_by=requester.id,
        )
        db.add(tool)
        await db.flush()

        if effect is not None:
            db.add(
                PermissionGrant(
                    organization_id=organization.id,
                    agent_id=agent.id,
                    tool_name=tool.name,
                    action="execute",
                    resource_pattern="*",
                    effect=effect,
                    created_by=requester.id,
                )
            )
            await db.flush()

    return organization, requester, agent, tool


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def conversations_url(organization_id, *suffix):
    base = f"/api/v1/organizations/{organization_id}/conversations"
    if suffix:
        base = f"{base}/{'/'.join(str(part) for part in suffix)}"
    return base


def tasks_url(organization_id, *suffix):
    base = f"/api/v1/organizations/{organization_id}/tasks"
    if suffix:
        base = f"{base}/{'/'.join(str(part) for part in suffix)}"
    return base


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_conversation_returns_201(client, db_session):
    organization, requester, agent, _tool = await setup_context(db_session)

    response = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id), "title": "Support"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["organization_id"] == str(organization.id)
    assert body["agent_id"] == str(agent.id)
    assert body["created_by"] == str(requester.id)
    assert body["status"] == "active"
    assert body["title"] == "Support"


@pytest.mark.asyncio
async def test_create_conversation_unknown_agent_returns_404(
    client, db_session
):
    organization, requester, _agent, _tool = await setup_context(db_session)

    response = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(uuid.uuid4())},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_create_conversation_disabled_agent_returns_409(
    client, db_session
):
    organization, requester, agent, _tool = await setup_context(
        db_session, agent_status="disabled"
    )

    response = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_create_conversation_requires_authentication(client, db_session):
    organization, _requester, agent, _tool = await setup_context(db_session)

    response = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_create_conversation_requires_membership(client, db_session):
    organization, _requester, agent, _tool = await setup_context(db_session)
    other = Organization(
        name="Outsider", slug=f"outsider-{uuid.uuid4().hex[:10]}"
    )
    db_session.add(other)
    await db_session.flush()
    outsider = await create_identity(db_session, other)

    response = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_create_conversation_rejects_unknown_fields(client, db_session):
    organization, requester, agent, _tool = await setup_context(db_session)

    response = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id), "unexpected": "value"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_list_and_get_conversations(client, db_session):
    organization, requester, agent, _tool = await setup_context(db_session)
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    listing = await client.get(
        conversations_url(organization.id),
        headers=headers,
    )
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [conversation_id]

    fetched = await client.get(
        conversations_url(organization.id, conversation_id),
        headers=headers,
    )
    assert fetched.status_code == 200
    assert fetched.json()["id"] == conversation_id


@pytest.mark.asyncio
async def test_get_unknown_conversation_returns_404(client, db_session):
    organization, requester, _agent, _tool = await setup_context(db_session)

    response = await client.get(
        conversations_url(organization.id, uuid.uuid4()),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_conversation_listing_is_organization_scoped(
    client, db_session
):
    organization, requester, agent, _tool = await setup_context(db_session)
    await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=auth_headers(requester.id),
    )

    other = Organization(
        name="Other", slug=f"other-{uuid.uuid4().hex[:10]}"
    )
    db_session.add(other)
    await db_session.flush()
    outsider = await create_identity(db_session, other)

    response = await client.get(
        conversations_url(other.id),
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 200
    assert response.json() == []


# ---------------------------------------------------------------------------
# Task submission and retrieval
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_submit_direct_final_answer_returns_201(client, db_session):
    organization, requester, agent, _tool = await setup_context(
        db_session, with_tool=False
    )
    registry.set_provider(FakeProvider([final_plan("Hello")]))
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    response = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "Say hello"},
        headers=headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["final_response"] == "Hello"
    assert body["conversation_id"] == conversation_id


@pytest.mark.asyncio
async def test_submit_tool_task_and_retrieve_detail(client, db_session):
    organization, requester, agent, tool = await setup_context(
        db_session, effect="allow"
    )
    registry.set_provider(
        FakeProvider(
            [tool_plan(tool.name, expression="6 * 7"), final_plan("42")]
        )
    )
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    submitted = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "What is 6 * 7?"},
        headers=headers,
    )
    assert submitted.status_code == 201
    task_id = submitted.json()["id"]

    detail = await client.get(
        tasks_url(organization.id, task_id),
        headers=headers,
    )
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "succeeded"
    assert len(body["tool_calls"]) == 1
    tool_call = body["tool_calls"][0]
    assert tool_call["status"] == "succeeded"
    assert tool_call["execution_id"] is not None
    # Raw arguments and handler output must never be serialized.
    assert "arguments" not in tool_call
    assert "result" not in tool_call


@pytest.mark.asyncio
async def test_submit_task_records_conversation_history(client, db_session):
    organization, requester, agent, _tool = await setup_context(
        db_session, with_tool=False
    )
    registry.set_provider(FakeProvider([final_plan("Hi there")]))
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "Greet me"},
        headers=headers,
    )

    messages = await client.get(
        conversations_url(organization.id, conversation_id, "messages"),
        headers=headers,
    )
    assert messages.status_code == 200
    roles = sorted(item["role"] for item in messages.json())
    assert roles == ["assistant", "user"]


@pytest.mark.asyncio
async def test_submit_task_unknown_conversation_returns_404(
    client, db_session
):
    organization, requester, _agent, _tool = await setup_context(db_session)

    response = await client.post(
        conversations_url(organization.id, uuid.uuid4(), "tasks"),
        json={"instruction": "hello"},
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_submit_blank_instruction_returns_422(client, db_session):
    organization, requester, agent, _tool = await setup_context(
        db_session, with_tool=False
    )
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    response = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "   "},
        headers=headers,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_submit_task_requires_authentication(client, db_session):
    organization, requester, agent, _tool = await setup_context(
        db_session, with_tool=False
    )

    conversation = Conversation(
        organization_id=organization.id,
        agent_id=agent.id,
        created_by=requester.id,
        status="active",
    )
    db_session.add(conversation)
    await db_session.flush()

    response = await client.post(
        conversations_url(organization.id, conversation.id, "tasks"),
        json={"instruction": "hello"},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_idempotent_submission_returns_same_task(client, db_session):
    organization, requester, agent, _tool = await setup_context(
        db_session, with_tool=False
    )
    provider = FakeProvider([final_plan("Once")])
    registry.set_provider(provider)
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    payload = {"instruction": "hello", "idempotency_key": "api-key-1"}

    first = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json=payload,
        headers=headers,
    )
    second = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json=payload,
        headers=headers,
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    # The provider must be called exactly once for a given idempotency key.
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_get_unknown_task_returns_404(client, db_session):
    organization, requester, _agent, _tool = await setup_context(db_session)

    response = await client.get(
        tasks_url(organization.id, uuid.uuid4()),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_tasks_filters_and_is_org_scoped(client, db_session):
    organization, requester, agent, _tool = await setup_context(
        db_session, with_tool=False
    )
    registry.set_provider(
        FakeProvider([final_plan("a"), final_plan("b")])
    )
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    task_ids = []
    for instruction in ("first", "second"):
        submitted = await client.post(
            conversations_url(organization.id, conversation_id, "tasks"),
            json={"instruction": instruction},
            headers=headers,
        )
        assert submitted.status_code == 201
        task_ids.append(submitted.json()["id"])

    listing = await client.get(tasks_url(organization.id), headers=headers)
    assert listing.status_code == 200
    assert {item["id"] for item in listing.json()} == set(task_ids)

    succeeded = await client.get(
        tasks_url(organization.id),
        params={"status": "succeeded"},
        headers=headers,
    )
    assert {item["id"] for item in succeeded.json()} == set(task_ids)

    other = Organization(
        name="Other", slug=f"other-{uuid.uuid4().hex[:10]}"
    )
    db_session.add(other)
    await db_session.flush()
    outsider = await create_identity(db_session, other)

    isolated = await client.get(
        tasks_url(other.id),
        headers=auth_headers(outsider.id),
    )
    assert isolated.status_code == 200
    assert isolated.json() == []


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_awaiting_task_returns_cancelled(client, db_session):
    organization, requester, agent, tool = await setup_context(
        db_session, effect="require_approval"
    )
    registry.set_provider(FakeProvider([tool_plan(tool.name, expression="1 + 1")]))
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    submitted = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "compute"},
        headers=headers,
    )
    assert submitted.status_code == 202
    task_id = submitted.json()["id"]

    cancelled = await client.post(
        tasks_url(organization.id, task_id, "cancel"),
        headers=headers,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cancel_terminal_task_returns_409(client, db_session):
    organization, requester, agent, _tool = await setup_context(
        db_session, with_tool=False
    )
    registry.set_provider(FakeProvider([final_plan("done")]))
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    submitted = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "hello"},
        headers=headers,
    )
    task_id = submitted.json()["id"]

    response = await client.post(
        tasks_url(organization.id, task_id, "cancel"),
        headers=headers,
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_cancel_unknown_task_returns_404(client, db_session):
    organization, requester, _agent, _tool = await setup_context(db_session)

    response = await client.post(
        tasks_url(organization.id, uuid.uuid4(), "cancel"),
        headers=auth_headers(requester.id),
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Approval-aware resume
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resume_without_approval_returns_409(client, db_session):
    organization, requester, agent, tool = await setup_context(
        db_session, effect="require_approval"
    )
    registry.set_provider(FakeProvider([tool_plan(tool.name, expression="1 + 1")]))
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    submitted = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "compute"},
        headers=headers,
    )
    task_id = submitted.json()["id"]

    response = await client.post(
        tasks_url(organization.id, task_id, "resume"),
        headers=headers,
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_approved_task_resumes_via_api(client, db_session):
    organization, requester, agent, tool = await setup_context(
        db_session, effect="require_approval"
    )
    reviewer = await create_identity(db_session, organization, role="admin")
    registry.set_provider(
        FakeProvider(
            [tool_plan(tool.name, expression="1 + 1"), final_plan("Two")]
        )
    )
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    submitted = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "compute"},
        headers=headers,
    )
    assert submitted.status_code == 202
    task_id = submitted.json()["id"]

    approval = await db_session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.organization_id == organization.id
        )
    )
    await review_approval_request(
        db_session,
        organization_id=organization.id,
        approval_id=approval.id,
        reviewer_id=reviewer.id,
        decision="approved",
    )

    resumed = await client.post(
        tasks_url(organization.id, task_id, "resume"),
        headers=headers,
    )

    assert resumed.status_code == 200
    assert resumed.json()["status"] == "succeeded"
    assert resumed.json()["final_response"] == "Two"


@pytest.mark.asyncio
async def test_resume_other_organization_task_is_isolated(
    client, db_session
):
    organization, requester, agent, tool = await setup_context(
        db_session, effect="require_approval"
    )
    registry.set_provider(FakeProvider([tool_plan(tool.name, expression="1 + 1")]))
    headers = auth_headers(requester.id)

    created = await client.post(
        conversations_url(organization.id),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    conversation_id = created.json()["id"]

    submitted = await client.post(
        conversations_url(organization.id, conversation_id, "tasks"),
        json={"instruction": "compute"},
        headers=headers,
    )
    task_id = submitted.json()["id"]

    other = Organization(
        name="Other", slug=f"other-{uuid.uuid4().hex[:10]}"
    )
    db_session.add(other)
    await db_session.flush()
    outsider = await create_identity(db_session, other)

    response = await client.post(
        tasks_url(other.id, task_id, "resume"),
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404
