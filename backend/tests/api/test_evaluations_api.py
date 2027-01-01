"""API tests for the organization-scoped evaluation endpoints."""

import json
import uuid

import pytest

from app.ai import AIResponse, TokenUsage, registry
from app.core.security import create_access_token, hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User


class FakeProvider:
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
        self.calls.append({"prompt": prompt})

        if not self._responses:
            raise AssertionError("FakeProvider ran out of responses")

        item = self._responses.pop(0)
        return AIResponse(
            text=json.dumps(item),
            model="fake-model",
            provider="fake",
            usage=TokenUsage(prompt_tokens=3, completion_tokens=2, total_tokens=5),
            structured=item,
        )


def final_plan(response="done"):
    return {"type": "final", "response": response}


@pytest.fixture(autouse=True)
def isolate_provider():
    registry.reset_provider()
    try:
        yield
    finally:
        registry.reset_provider()


async def create_identity(db, organization, role="developer"):
    user = User(
        full_name=f"Eval API {role}",
        email=f"eval-api-{role}-{uuid.uuid4().hex[:10]}@example.com",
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
        name="Evaluation API Org",
        slug=f"eval-api-{uuid.uuid4().hex[:10]}",
    )
    db.add(organization)
    await db.flush()
    return organization


async def create_agent(db, organization, user):
    agent = Agent(
        organization_id=organization.id,
        name=f"Eval API Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        status="active",
        created_by=user.id,
    )
    db.add(agent)
    await db.flush()
    return agent


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def eval_url(organization_id, *suffix):
    base = f"/api/v1/organizations/{organization_id}/evaluations"
    if suffix:
        base = f"{base}/{'/'.join(str(part) for part in suffix)}"
    return base


@pytest.mark.asyncio
async def test_create_task_set_requires_authentication(client, db_session):
    organization = await setup_org(db_session)

    response = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Smoke"},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_create_task_set_requires_membership(client, db_session):
    organization = await setup_org(db_session)
    other = await setup_org(db_session)
    outsider = await create_identity(db_session, other, role="admin")

    response = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Smoke"},
        headers=auth_headers(outsider.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_viewer_cannot_create_task_set(client, db_session):
    organization = await setup_org(db_session)
    viewer = await create_identity(db_session, organization, role="viewer")

    response = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Smoke"},
        headers=auth_headers(viewer.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_developer_creates_and_lists_task_sets(client, db_session):
    organization = await setup_org(db_session)
    developer = await create_identity(db_session, organization, role="developer")
    headers = auth_headers(developer.id)

    created = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Smoke", "description": "basic"},
        headers=headers,
    )
    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "Smoke"
    assert body["case_count"] == 0

    task_set_id = body["id"]

    added = await client.post(
        eval_url(organization.id, "task-sets", task_set_id, "cases"),
        json={"name": "case-1", "instruction": "say done",
              "expected_output": "done"},
        headers=headers,
    )
    assert added.status_code == 201
    assert added.json()["sequence"] == 1

    listing = await client.get(
        eval_url(organization.id, "task-sets"),
        headers=headers,
    )
    assert listing.status_code == 200
    assert listing.json()[0]["case_count"] == 1

    fetched = await client.get(
        eval_url(organization.id, "task-sets", task_set_id),
        headers=headers,
    )
    assert fetched.status_code == 200
    assert fetched.json()["case_count"] == 1


@pytest.mark.asyncio
async def test_duplicate_task_set_name_returns_409(client, db_session):
    organization = await setup_org(db_session)
    developer = await create_identity(db_session, organization, role="developer")
    headers = auth_headers(developer.id)

    first = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Dup"},
        headers=headers,
    )
    assert first.status_code == 201

    second = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Dup"},
        headers=headers,
    )
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_get_unknown_task_set_returns_404(client, db_session):
    organization = await setup_org(db_session)
    developer = await create_identity(db_session, organization, role="developer")

    response = await client.get(
        eval_url(organization.id, "task-sets", uuid.uuid4()),
        headers=auth_headers(developer.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_run_and_review_evaluation_via_api(client, db_session):
    organization = await setup_org(db_session)
    developer = await create_identity(db_session, organization, role="developer")
    agent = await create_agent(db_session, organization, developer)
    headers = auth_headers(developer.id)

    registry.set_provider(
        FakeProvider([final_plan("done"), final_plan("nope")])
    )

    created = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Run"},
        headers=headers,
    )
    task_set_id = created.json()["id"]

    await client.post(
        eval_url(organization.id, "task-sets", task_set_id, "cases"),
        json={"name": "match", "instruction": "say done",
              "expected_output": "done"},
        headers=headers,
    )
    await client.post(
        eval_url(organization.id, "task-sets", task_set_id, "cases"),
        json={"name": "mismatch", "instruction": "say other",
              "expected_output": "other"},
        headers=headers,
    )

    run_response = await client.post(
        eval_url(organization.id, "task-sets", task_set_id, "runs"),
        json={"agent_id": str(agent.id)},
        headers=headers,
    )
    assert run_response.status_code == 201
    run_body = run_response.json()
    assert run_body["status"] == "succeeded"
    assert run_body["total_cases"] == 2
    assert run_body["passed_cases"] == 1
    assert run_body["failed_cases"] == 1

    run_id = run_body["id"]

    detail = await client.get(
        eval_url(organization.id, "runs", run_id),
        headers=headers,
    )
    assert detail.status_code == 200
    results = detail.json()["results"]
    assert len(results) == 2

    mismatch = next(r for r in results if r["case_name"] == "mismatch")
    assert mismatch["automated_passed"] is False
    assert mismatch["human_passed"] is None

    reviewed = await client.post(
        eval_url(organization.id, "results", mismatch["id"], "review"),
        json={"passed": True, "notes": "ok"},
        headers=headers,
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["human_passed"] is True
    assert reviewed.json()["automated_passed"] is False

    metrics = await client.get(
        eval_url(organization.id, "metrics"),
        headers=headers,
    )
    assert metrics.status_code == 200
    metrics_body = metrics.json()
    assert metrics_body["runs"] == 1
    assert metrics_body["completed_runs"] == 1
    assert metrics_body["passed"] == 1
    assert metrics_body["failed"] == 1
    assert metrics_body["pass_rate"] == pytest.approx(0.5)
    assert metrics_body["human_reviewed"] == 1


@pytest.mark.asyncio
async def test_viewer_cannot_run_evaluation(client, db_session):
    organization = await setup_org(db_session)
    developer = await create_identity(db_session, organization, role="developer")
    viewer = await create_identity(db_session, organization, role="viewer")
    agent = await create_agent(db_session, organization, developer)

    created = await client.post(
        eval_url(organization.id, "task-sets"),
        json={"name": "Restricted"},
        headers=auth_headers(developer.id),
    )
    task_set_id = created.json()["id"]

    response = await client.post(
        eval_url(organization.id, "task-sets", task_set_id, "runs"),
        json={"agent_id": str(agent.id)},
        headers=auth_headers(viewer.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_evaluation_is_organization_scoped(client, db_session):
    org_a = await setup_org(db_session)
    developer_a = await create_identity(db_session, org_a, role="developer")
    created = await client.post(
        eval_url(org_a.id, "task-sets"),
        json={"name": "Scoped"},
        headers=auth_headers(developer_a.id),
    )
    task_set_id = created.json()["id"]

    org_b = await setup_org(db_session)
    developer_b = await create_identity(db_session, org_b, role="developer")

    listing = await client.get(
        eval_url(org_b.id, "task-sets"),
        headers=auth_headers(developer_b.id),
    )
    assert listing.status_code == 200
    assert listing.json() == []

    fetched = await client.get(
        eval_url(org_b.id, "task-sets", task_set_id),
        headers=auth_headers(developer_b.id),
    )
    assert fetched.status_code == 404


@pytest.mark.asyncio
async def test_metrics_empty_dataset(client, db_session):
    organization = await setup_org(db_session)
    developer = await create_identity(db_session, organization, role="developer")

    response = await client.get(
        eval_url(organization.id, "metrics"),
        headers=auth_headers(developer.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["runs"] == 0
    assert body["total_results"] == 0
    assert body["pass_rate"] is None
