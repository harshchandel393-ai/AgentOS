"""Integration tests for the MVP evaluation service.

Each case runs through the real runtime: only the AI provider is a deterministic
double, so no credentials or network access are required. Scoring is
deterministic and the agent's recorded output is what gets scored.
"""

import json
import uuid
from decimal import Decimal

import pytest

from app.ai import AIResponse, TokenUsage
from app.core.security import hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.services.evaluation_service import (
    EvaluationConflictError,
    EvaluationNotFoundError,
    add_case,
    case_counts,
    compute_metrics,
    create_task_set,
    get_run,
    list_results,
    review_result,
    run_evaluation,
)


class FakeProvider:
    """A deterministic provider matching the runtime protocol."""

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
            usage=TokenUsage(
                prompt_tokens=3, completion_tokens=2, total_tokens=5
            ),
            structured=item,
        )


def final_plan(response="done"):
    return {"type": "final", "response": response}


async def setup(db):
    organization = Organization(
        name="Evaluation Org",
        slug=f"evaluation-{uuid.uuid4().hex[:10]}",
    )
    db.add(organization)
    await db.flush()

    user = User(
        full_name="Evaluation Tester",
        email=f"evaluation-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db.add(user)
    await db.flush()

    db.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="developer",
            is_active=True,
        )
    )
    await db.flush()

    agent = Agent(
        organization_id=organization.id,
        name=f"Eval Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        status="active",
        created_by=user.id,
    )
    db.add(agent)
    await db.flush()

    return organization, user, agent


@pytest.mark.asyncio
async def test_create_task_set_and_reject_duplicate_name(db_session):
    organization, user, _agent = await setup(db_session)

    task_set = await create_task_set(
        db_session,
        organization_id=organization.id,
        created_by=user.id,
        name="Smoke",
        description="basic checks",
    )

    assert task_set.name == "Smoke"
    assert task_set.organization_id == organization.id

    with pytest.raises(EvaluationConflictError):
        await create_task_set(
            db_session,
            organization_id=organization.id,
            created_by=user.id,
            name="Smoke",
        )


@pytest.mark.asyncio
async def test_add_case_requires_existing_task_set(db_session):
    organization, _user, _agent = await setup(db_session)

    with pytest.raises(EvaluationNotFoundError):
        await add_case(
            db_session,
            organization_id=organization.id,
            task_set_id=uuid.uuid4(),
            name="orphan",
            instruction="do it",
        )


@pytest.mark.asyncio
async def test_case_sequence_auto_increments(db_session):
    organization, user, _agent = await setup(db_session)
    task_set = await create_task_set(
        db_session,
        organization_id=organization.id,
        created_by=user.id,
        name="Sequenced",
    )

    first = await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="one",
        instruction="a",
    )
    second = await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="two",
        instruction="b",
    )

    assert first.sequence == 1
    assert second.sequence == 2

    counts = await case_counts(
        db_session,
        organization_id=organization.id,
        task_set_ids=[task_set.id],
    )
    assert counts[task_set.id] == 2


@pytest.mark.asyncio
async def test_run_evaluation_scores_and_persists_results(db_session):
    organization, user, agent = await setup(db_session)
    task_set = await create_task_set(
        db_session,
        organization_id=organization.id,
        created_by=user.id,
        name="Scored",
    )

    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="match",
        instruction="say done",
        expected_output="done",
    )
    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="mismatch",
        instruction="say other",
        expected_output="other",
    )
    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="undetermined",
        instruction="say anything",
    )

    provider = FakeProvider(
        [final_plan("done"), final_plan("done"), final_plan("anything")]
    )

    run = await run_evaluation(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        agent_id=agent.id,
        created_by=user.id,
        provider=provider,
    )

    assert run.status == "succeeded"
    assert run.total_cases == 3
    assert run.passed_cases == 1
    assert run.failed_cases == 1
    assert run.completed_at is not None

    results = await list_results(
        db_session, organization_id=organization.id, run_id=run.id
    )
    assert len(results) == 3

    by_name = {result.case_name: result for result in results}

    passed = by_name["match"]
    assert passed.automated_passed is True
    assert passed.automated_score == Decimal("1.0000")
    assert passed.actual_output == "done"
    assert passed.human_passed is None

    failed = by_name["mismatch"]
    assert failed.automated_passed is False
    assert failed.automated_score == Decimal("0.0000")
    assert failed.automated_reason == "output_mismatch"
    assert failed.actual_output == "done"

    undetermined = by_name["undetermined"]
    assert undetermined.automated_passed is None
    assert undetermined.automated_score is None
    assert undetermined.automated_reason == "no_criteria"


@pytest.mark.asyncio
async def test_human_review_is_separate_from_automated_score(db_session):
    organization, user, agent = await setup(db_session)
    task_set = await create_task_set(
        db_session,
        organization_id=organization.id,
        created_by=user.id,
        name="Reviewed",
    )

    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="case",
        instruction="say x",
        expected_output="x",
    )

    run = await run_evaluation(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        agent_id=agent.id,
        created_by=user.id,
        provider=FakeProvider([final_plan("y")]),
    )

    results = await list_results(
        db_session, organization_id=organization.id, run_id=run.id
    )
    assert results[0].automated_passed is False

    reviewed = await review_result(
        db_session,
        organization_id=organization.id,
        result_id=results[0].id,
        reviewed_by=user.id,
        passed=True,
        notes="acceptable in practice",
    )

    # Human verdict is recorded without overwriting the machine verdict.
    assert reviewed.human_passed is True
    assert reviewed.human_notes == "acceptable in practice"
    assert reviewed.reviewed_by == user.id
    assert reviewed.reviewed_at is not None
    assert reviewed.automated_passed is False


@pytest.mark.asyncio
async def test_compute_metrics_aggregates_persisted_runs(db_session):
    organization, user, agent = await setup(db_session)
    task_set = await create_task_set(
        db_session,
        organization_id=organization.id,
        created_by=user.id,
        name="Metrics",
    )

    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="match",
        instruction="say done",
        expected_output="done",
    )
    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="mismatch",
        instruction="say other",
        expected_output="other",
    )
    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="undetermined",
        instruction="say anything",
    )

    run = await run_evaluation(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        agent_id=agent.id,
        created_by=user.id,
        provider=FakeProvider(
            [final_plan("done"), final_plan("done"), final_plan("anything")]
        ),
    )

    results = await list_results(
        db_session, organization_id=organization.id, run_id=run.id
    )
    mismatch = next(r for r in results if r.case_name == "mismatch")

    await review_result(
        db_session,
        organization_id=organization.id,
        result_id=mismatch.id,
        reviewed_by=user.id,
        passed=True,
    )

    metrics = await compute_metrics(
        db_session, organization_id=organization.id
    )

    assert metrics.runs == 1
    assert metrics.completed_runs == 1
    assert metrics.total_results == 3
    assert metrics.passed == 1
    assert metrics.failed == 1
    assert metrics.undetermined == 1
    assert metrics.pass_rate == pytest.approx(0.5)
    assert metrics.human_reviewed == 1
    assert metrics.human_passed == 1


@pytest.mark.asyncio
async def test_metrics_empty_without_runs(db_session):
    organization, _user, _agent = await setup(db_session)

    metrics = await compute_metrics(
        db_session, organization_id=organization.id
    )

    assert metrics.runs == 0
    assert metrics.total_results == 0
    assert metrics.pass_rate is None


@pytest.mark.asyncio
async def test_evaluation_is_organization_scoped(db_session):
    organization, user, agent = await setup(db_session)
    task_set = await create_task_set(
        db_session,
        organization_id=organization.id,
        created_by=user.id,
        name="Scoped",
    )
    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="case",
        instruction="say x",
        expected_output="x",
    )

    # A run created under another organization cannot touch this task set.
    other_org = Organization(
        name="Other Eval Org",
        slug=f"other-eval-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_org)
    await db_session.flush()

    with pytest.raises(EvaluationNotFoundError):
        await run_evaluation(
            db_session,
            organization_id=other_org.id,
            task_set_id=task_set.id,
            agent_id=agent.id,
            created_by=user.id,
            provider=FakeProvider([final_plan("x")]),
        )

    with pytest.raises(EvaluationNotFoundError):
        await review_result(
            db_session,
            organization_id=other_org.id,
            result_id=uuid.uuid4(),
            reviewed_by=user.id,
            passed=True,
        )


@pytest.mark.asyncio
async def test_rerunning_creates_distinct_runs(db_session):
    """A retry is a new run; results never merge across runs."""

    organization, user, agent = await setup(db_session)
    task_set = await create_task_set(
        db_session,
        organization_id=organization.id,
        created_by=user.id,
        name="Retried",
    )
    await add_case(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        name="case",
        instruction="say x",
        expected_output="x",
    )

    first = await run_evaluation(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        agent_id=agent.id,
        created_by=user.id,
        provider=FakeProvider([final_plan("x")]),
    )
    second = await run_evaluation(
        db_session,
        organization_id=organization.id,
        task_set_id=task_set.id,
        agent_id=agent.id,
        created_by=user.id,
        provider=FakeProvider([final_plan("x")]),
    )

    assert first.id != second.id

    metrics = await compute_metrics(
        db_session, organization_id=organization.id
    )
    assert metrics.runs == 2
    assert metrics.total_results == 2
    assert metrics.passed == 2

    fetched = await get_run(
        db_session, organization_id=organization.id, run_id=second.id
    )
    assert fetched is not None
    assert fetched.id == second.id
