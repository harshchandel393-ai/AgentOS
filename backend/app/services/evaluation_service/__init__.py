"""MVP evaluation: task sets, deterministic runs and human review.

The Blueprint (Phase 12) asks for a *small* evaluation task set — this is the
MVP, not an advanced evaluation platform. It provides:

* task-set representation (a named set of cases, each with deterministic
  criteria);
* evaluation execution against one agent, reusing the **existing** runtime and
  execution gateway so every tool call is still authorized and audited;
* the agent's actual recorded output and tool-call statuses;
* deterministic scoring (see :mod:`.scoring`) with no model-as-judge;
* persisted results, per-run aggregate metrics and an explicit, separate
  human-review record.

Everything is organization-scoped. A model is only ever described as
"evaluated" when an :class:`EvaluationRun` row exists for it.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import AIProvider
from app.models.agent import Agent
from app.models.evaluation_case import EvaluationCase
from app.models.evaluation_result import EvaluationResult
from app.models.evaluation_run import EvaluationRun
from app.models.evaluation_task_set import EvaluationTaskSet
from app.services.evaluation_service.scoring import (
    FAIL_SCORE,
    CaseCriteria,
    CaseScore,
    ToolCallOutcome,
    score_case,
)
from app.services.runtime_service import (
    RuntimeLimits,
    TaskError,
    create_conversation,
    list_task_tool_calls,
    submit_task,
)

MAX_CASES_PER_TASK_SET = 50


class EvaluationError(Exception):
    """Base exception for evaluation failures."""


class EvaluationNotFoundError(EvaluationError):
    """Raised when a task set, agent, run or result cannot be found."""


class EvaluationConflictError(EvaluationError):
    """Raised when a name collides or state forbids the operation."""


class EvaluationValidationError(EvaluationError):
    """Raised when a request violates an evaluation rule."""


@dataclass(frozen=True)
class EvaluationMetrics:
    """Aggregate evaluation metrics across one organization's runs."""

    runs: int
    completed_runs: int
    total_results: int
    passed: int
    failed: int
    undetermined: int
    pass_rate: float | None
    human_reviewed: int
    human_passed: int


async def create_task_set(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    created_by: uuid.UUID,
    name: str,
    description: str | None = None,
) -> EvaluationTaskSet:
    """Create an organization-scoped evaluation task set."""

    task_set = EvaluationTaskSet(
        organization_id=organization_id,
        created_by=created_by,
        name=name,
        description=description,
    )

    db.add(task_set)

    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise EvaluationConflictError(
            "An evaluation task set with that name already exists."
        ) from None

    await db.commit()
    await db.refresh(task_set)
    return task_set


async def list_task_sets(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    cursor: tuple[datetime, uuid.UUID] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[EvaluationTaskSet]:
    """Return organization task sets in stable reverse order."""

    query = select(EvaluationTaskSet).where(
        EvaluationTaskSet.organization_id == organization_id
    )

    if cursor is not None:
        cursor_created_at, cursor_id = cursor
        query = query.where(
            or_(
                EvaluationTaskSet.created_at < cursor_created_at,
                and_(
                    EvaluationTaskSet.created_at == cursor_created_at,
                    EvaluationTaskSet.id < cursor_id,
                ),
            )
        )

    query = query.order_by(
        EvaluationTaskSet.created_at.desc(),
        EvaluationTaskSet.id.desc(),
    ).limit(limit)

    if cursor is None:
        query = query.offset(offset)

    return list((await db.scalars(query)).all())


async def get_task_set(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    task_set_id: uuid.UUID,
) -> EvaluationTaskSet | None:
    return await db.scalar(
        select(EvaluationTaskSet).where(
            EvaluationTaskSet.id == task_set_id,
            EvaluationTaskSet.organization_id == organization_id,
        )
    )


async def add_case(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    task_set_id: uuid.UUID,
    name: str,
    instruction: str,
    expected_output: str | None = None,
    expected_tool_name: str | None = None,
    expect_denial: bool = False,
    sequence: int | None = None,
) -> EvaluationCase:
    """Append a case to a task set.

    ``sequence`` defaults to "after the last case". The name must be unique
    within the task set.
    """

    task_set = await get_task_set(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
    )

    if task_set is None:
        raise EvaluationNotFoundError("Evaluation task set not found.")

    existing = int(
        await db.scalar(
            select(func.count()).select_from(EvaluationCase).where(
                EvaluationCase.organization_id == organization_id,
                EvaluationCase.task_set_id == task_set_id,
            )
        )
        or 0
    )

    if existing >= MAX_CASES_PER_TASK_SET:
        raise EvaluationValidationError(
            "The task set has reached its maximum number of cases."
        )

    if sequence is None:
        last = await db.scalar(
            select(func.max(EvaluationCase.sequence)).where(
                EvaluationCase.task_set_id == task_set_id,
            )
        )
        sequence = int(last) + 1 if last is not None else 1

    case = EvaluationCase(
        organization_id=organization_id,
        task_set_id=task_set_id,
        name=name,
        instruction=instruction,
        expected_output=expected_output,
        expected_tool_name=expected_tool_name,
        expect_denial=expect_denial,
        sequence=sequence,
    )

    db.add(case)

    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise EvaluationConflictError(
            "An evaluation case with that name already exists in the set."
        ) from None

    await db.commit()
    await db.refresh(case)
    return case


async def case_counts(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    task_set_ids: list[uuid.UUID],
) -> dict[uuid.UUID, int]:
    """Return the number of cases in each of ``task_set_ids``.

    Used to decorate task-set listings; a task set with no cases is simply
    absent from the mapping (callers default to ``0``).
    """

    if not task_set_ids:
        return {}

    rows = (
        await db.execute(
            select(EvaluationCase.task_set_id, func.count())
            .where(
                EvaluationCase.organization_id == organization_id,
                EvaluationCase.task_set_id.in_(task_set_ids),
            )
            .group_by(EvaluationCase.task_set_id)
        )
    ).all()

    return {task_set_id: int(count) for task_set_id, count in rows}


async def list_cases(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    task_set_id: uuid.UUID,
) -> list[EvaluationCase]:
    """Return a task set's cases in sequence order."""

    rows = await db.scalars(
        select(EvaluationCase)
        .where(
            EvaluationCase.organization_id == organization_id,
            EvaluationCase.task_set_id == task_set_id,
        )
        .order_by(EvaluationCase.sequence, EvaluationCase.id)
    )

    return list(rows.all())


async def list_runs(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    task_set_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
    cursor: tuple[datetime, uuid.UUID] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[EvaluationRun]:
    """Return organization evaluation runs in stable reverse order."""

    query = select(EvaluationRun).where(
        EvaluationRun.organization_id == organization_id
    )

    if task_set_id is not None:
        query = query.where(EvaluationRun.task_set_id == task_set_id)

    if agent_id is not None:
        query = query.where(EvaluationRun.agent_id == agent_id)

    if cursor is not None:
        cursor_created_at, cursor_id = cursor
        query = query.where(
            or_(
                EvaluationRun.created_at < cursor_created_at,
                and_(
                    EvaluationRun.created_at == cursor_created_at,
                    EvaluationRun.id < cursor_id,
                ),
            )
        )

    query = query.order_by(
        EvaluationRun.created_at.desc(),
        EvaluationRun.id.desc(),
    ).limit(limit)

    if cursor is None:
        query = query.offset(offset)

    return list((await db.scalars(query)).all())


async def get_run(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    run_id: uuid.UUID,
) -> EvaluationRun | None:
    return await db.scalar(
        select(EvaluationRun).where(
            EvaluationRun.id == run_id,
            EvaluationRun.organization_id == organization_id,
        )
    )


async def list_results(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    run_id: uuid.UUID,
) -> list[EvaluationResult]:
    """Return a run's per-case results in evaluation order."""

    rows = await db.scalars(
        select(EvaluationResult)
        .where(
            EvaluationResult.organization_id == organization_id,
            EvaluationResult.run_id == run_id,
        )
        .order_by(EvaluationResult.created_at, EvaluationResult.id)
    )

    return list(rows.all())


async def run_evaluation(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    task_set_id: uuid.UUID,
    agent_id: uuid.UUID,
    created_by: uuid.UUID,
    provider: AIProvider | None = None,
    limits: RuntimeLimits | None = None,
) -> EvaluationRun:
    """Execute every case in a task set against one agent and score it.

    Each case is submitted through the normal runtime, so the agent can only
    reach the platform through fully authorized, audited tool calls. The
    agent's recorded final output and tool-call statuses are scored
    deterministically and persisted. A case whose execution fails is recorded
    as undetermined rather than silently counted as a pass.
    """

    task_set = await get_task_set(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
    )

    if task_set is None:
        raise EvaluationNotFoundError("Evaluation task set not found.")

    agent = await db.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.organization_id == organization_id,
        )
    )

    if agent is None:
        raise EvaluationNotFoundError("Agent not found.")

    cases = await list_cases(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
    )

    run = EvaluationRun(
        organization_id=organization_id,
        task_set_id=task_set_id,
        agent_id=agent_id,
        created_by=created_by,
        status="running",
        total_cases=len(cases),
        started_at=datetime.now(UTC),
    )

    db.add(run)
    await db.flush()
    await db.commit()

    passed = 0
    failed = 0
    error_messages: list[str] = []

    for case in cases:
        criteria = CaseCriteria(
            expected_output=case.expected_output,
            expected_tool_name=case.expected_tool_name,
            expect_denial=bool(case.expect_denial),
        )

        actual_output: str | None = None
        tool_calls: list[ToolCallOutcome] = []
        denied_count = 0
        tool_error_count = 0
        case_error: str | None = None

        try:
            conversation = await create_conversation(
                db,
                organization_id=organization_id,
                agent_id=agent_id,
                created_by=created_by,
                title=f"Evaluation: {case.name}",
            )

            task = await submit_task(
                db,
                organization_id=organization_id,
                conversation_id=conversation.id,
                created_by=created_by,
                instruction=case.instruction,
                provider=provider,
                limits=limits,
            )

            recorded_calls = await list_task_tool_calls(
                db,
                organization_id=organization_id,
                task_id=task.id,
            )

            tool_calls = [
                ToolCallOutcome(
                    tool_name=call.tool_name,
                    status=call.status,
                )
                for call in recorded_calls
            ]

            denied_count = sum(
                1 for call in recorded_calls if call.status == "denied"
            )
            tool_error_count = sum(
                1 for call in recorded_calls if call.status == "failed"
            )
            actual_output = task.final_response

            if task.status == "failed":
                case_error = task.error_code or "task_failed"
        except TaskError as exc:
            case_error = "case_execution_error"
            error_messages.append(f"{case.name}: {exc}")

        score = score_case(
            criteria=criteria,
            actual_output=actual_output,
            tool_calls=tool_calls,
        )

        reason = score.reason

        if case_error is not None:
            # A run that errored is never credited with a pass; it is recorded
            # as failed when it had criteria, or undetermined when it did not.
            if score.passed is not None:
                score = CaseScore(
                    passed=False,
                    score=FAIL_SCORE,
                    reason=case_error,
                )

            reason = case_error

        if score.passed is True:
            passed += 1
        elif score.passed is False:
            failed += 1

        result = EvaluationResult(
            organization_id=organization_id,
            run_id=run.id,
            case_id=case.id,
            case_name=case.name,
            actual_output=actual_output,
            automated_passed=score.passed,
            automated_score=score.score,
            automated_reason=reason[:200],
            denied_count=denied_count,
            tool_error_count=tool_error_count,
        )

        db.add(result)

    run.status = "succeeded"
    run.passed_cases = passed
    run.failed_cases = failed
    run.completed_at = datetime.now(UTC)

    if error_messages:
        run.error_message = "; ".join(error_messages)[:2000]

    await db.commit()
    await db.refresh(run)
    return run


async def review_result(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    result_id: uuid.UUID,
    reviewed_by: uuid.UUID,
    passed: bool,
    notes: str | None = None,
) -> EvaluationResult:
    """Record an explicit human review for one evaluation result.

    Human review is stored in its own ``human_*`` fields and never overwrites
    the automated score.
    """

    result = await db.scalar(
        select(EvaluationResult).where(
            EvaluationResult.id == result_id,
            EvaluationResult.organization_id == organization_id,
        )
    )

    if result is None:
        raise EvaluationNotFoundError("Evaluation result not found.")

    result.human_passed = passed
    result.human_notes = notes
    result.reviewed_by = reviewed_by
    result.reviewed_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(result)
    return result


async def compute_metrics(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    task_set_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
) -> EvaluationMetrics:
    """Aggregate evaluation metrics from persisted runs and results."""

    run_conditions = [
        EvaluationRun.organization_id == organization_id,
    ]

    if task_set_id is not None:
        run_conditions.append(EvaluationRun.task_set_id == task_set_id)

    if agent_id is not None:
        run_conditions.append(EvaluationRun.agent_id == agent_id)

    run_ids = (
        await db.scalars(
            select(EvaluationRun.id).where(*run_conditions)
        )
    ).all()

    runs = int(
        await db.scalar(
            select(func.count()).select_from(EvaluationRun).where(
                *run_conditions
            )
        )
        or 0
    )

    completed_runs = int(
        await db.scalar(
            select(func.count()).select_from(EvaluationRun).where(
                *run_conditions,
                EvaluationRun.status == "succeeded",
            )
        )
        or 0
    )

    if not run_ids:
        return EvaluationMetrics(
            runs=runs,
            completed_runs=completed_runs,
            total_results=0,
            passed=0,
            failed=0,
            undetermined=0,
            pass_rate=None,
            human_reviewed=0,
            human_passed=0,
        )

    result_conditions = [
        EvaluationResult.organization_id == organization_id,
        EvaluationResult.run_id.in_(list(run_ids)),
    ]

    (
        total_results,
        passed,
        failed,
        undetermined,
        human_reviewed,
        human_passed,
    ) = (
        await db.execute(
            select(
                func.count(EvaluationResult.id),
                func.count(EvaluationResult.id).filter(
                    EvaluationResult.automated_passed.is_(True)
                ),
                func.count(EvaluationResult.id).filter(
                    EvaluationResult.automated_passed.is_(False)
                ),
                func.count(EvaluationResult.id).filter(
                    EvaluationResult.automated_passed.is_(None)
                ),
                func.count(EvaluationResult.id).filter(
                    EvaluationResult.human_passed.is_not(None)
                ),
                func.count(EvaluationResult.id).filter(
                    EvaluationResult.human_passed.is_(True)
                ),
            ).where(*result_conditions)
        )
    ).one()

    scored = int(passed) + int(failed)

    return EvaluationMetrics(
        runs=runs,
        completed_runs=completed_runs,
        total_results=int(total_results),
        passed=int(passed),
        failed=int(failed),
        undetermined=int(undetermined),
        pass_rate=(int(passed) / scored) if scored else None,
        human_reviewed=int(human_reviewed),
        human_passed=int(human_passed),
    )
