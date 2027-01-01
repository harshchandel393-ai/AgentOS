"""Organization-scoped evaluation API (Blueprint §5, Phase 12 — MVP).

Evaluation is the Blueprint's *advanced* capability, so this MVP is
deliberately small: named task sets of deterministic cases, a run that
executes each case against one agent through the normal runtime, automated
scoring, an explicitly separate human review, and aggregate metrics.

Reading requires ``VIEW``; creating task sets/cases requires
``EDIT_REGISTRY``; running and reviewing requires ``RUN_AGENTS``. A model is
only ever described as evaluated when an :class:`EvaluationRun` row exists.
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_capability
from app.core.pagination import (
    MAX_CURSOR_LENGTH,
    InvalidCursorError,
    decode_cursor,
    trim_page,
)
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.schemas.evaluations import (
    EvaluationCaseCreate,
    EvaluationCaseResponse,
    EvaluationMetricsResponse,
    EvaluationResultResponse,
    EvaluationReviewRequest,
    EvaluationRunCreate,
    EvaluationRunDetailResponse,
    EvaluationRunResponse,
    EvaluationTaskSetCreate,
    EvaluationTaskSetResponse,
)
from app.services.evaluation_service import (
    EvaluationConflictError,
    EvaluationNotFoundError,
    EvaluationValidationError,
    add_case,
    case_counts,
    compute_metrics,
    create_task_set,
    get_run,
    get_task_set,
    list_cases,
    list_results,
    list_runs,
    list_task_sets,
    review_result,
    run_evaluation,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/evaluations",
    tags=["Evaluations"],
)


def _evaluation_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, EvaluationNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )

    if isinstance(exc, EvaluationConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )

    if isinstance(exc, EvaluationValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )

    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="The request could not be processed.",
    )


def _decode_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    if cursor is None:
        return None

    try:
        return decode_cursor(cursor)
    except InvalidCursorError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The pagination cursor is invalid.",
        ) from exc


def _task_set_response(
    task_set,
    counts: dict[UUID, int],
) -> EvaluationTaskSetResponse:
    response = EvaluationTaskSetResponse.model_validate(task_set)
    response.case_count = counts.get(task_set.id, 0)
    return response


@router.post(
    "/task-sets",
    response_model=EvaluationTaskSetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization_evaluation_task_set(
    organization_id: UUID,
    task_set_data: EvaluationTaskSetCreate,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.EDIT_REGISTRY)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Create an evaluation task set (a named collection of cases)."""

    try:
        task_set = await create_task_set(
            db,
            organization_id=organization_id,
            created_by=membership.user_id,
            name=task_set_data.name,
            description=task_set_data.description,
        )
    except EvaluationConflictError as exc:
        await db.rollback()
        raise _evaluation_http_error(exc) from None

    return _task_set_response(task_set, {})


@router.get(
    "/task-sets",
    response_model=list[EvaluationTaskSetResponse],
)
async def list_organization_evaluation_task_sets(
    organization_id: UUID,
    response: Response,
    cursor: str | None = Query(default=None, max_length=MAX_CURSOR_LENGTH),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """List the organization's evaluation task sets (newest first)."""

    decoded_cursor = _decode_cursor(cursor)

    task_sets = await list_task_sets(
        db,
        organization_id=organization_id,
        cursor=decoded_cursor,
        limit=limit + 1,
        offset=offset,
    )

    page, next_cursor = trim_page(task_sets, limit=limit)

    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor

    counts = await case_counts(
        db,
        organization_id=organization_id,
        task_set_ids=[task_set.id for task_set in page],
    )

    return [
        _task_set_response(task_set, counts) for task_set in page
    ]


@router.get(
    "/task-sets/{task_set_id}",
    response_model=EvaluationTaskSetResponse,
)
async def get_organization_evaluation_task_set(
    organization_id: UUID,
    task_set_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve one evaluation task set."""

    task_set = await get_task_set(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
    )

    if task_set is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evaluation task set not found.",
        )

    counts = await case_counts(
        db,
        organization_id=organization_id,
        task_set_ids=[task_set.id],
    )

    return _task_set_response(task_set, counts)


@router.post(
    "/task-sets/{task_set_id}/cases",
    response_model=EvaluationCaseResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization_evaluation_case(
    organization_id: UUID,
    task_set_id: UUID,
    case_data: EvaluationCaseCreate,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.EDIT_REGISTRY)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Append a case to a task set."""

    try:
        return await add_case(
            db,
            organization_id=organization_id,
            task_set_id=task_set_id,
            name=case_data.name,
            instruction=case_data.instruction,
            expected_output=case_data.expected_output,
            expected_tool_name=case_data.expected_tool_name,
            expect_denial=case_data.expect_denial,
            sequence=case_data.sequence,
        )
    except (
        EvaluationNotFoundError,
        EvaluationConflictError,
        EvaluationValidationError,
    ) as exc:
        await db.rollback()
        raise _evaluation_http_error(exc) from None


@router.get(
    "/task-sets/{task_set_id}/cases",
    response_model=list[EvaluationCaseResponse],
)
async def list_organization_evaluation_cases(
    organization_id: UUID,
    task_set_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """List a task set's cases in sequence order."""

    task_set = await get_task_set(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
    )

    if task_set is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evaluation task set not found.",
        )

    return await list_cases(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
    )


@router.post(
    "/task-sets/{task_set_id}/runs",
    response_model=EvaluationRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization_evaluation_run(
    organization_id: UUID,
    task_set_id: UUID,
    run_data: EvaluationRunCreate,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Execute a task set against an agent and persist the scored results."""

    try:
        return await run_evaluation(
            db,
            organization_id=organization_id,
            task_set_id=task_set_id,
            agent_id=run_data.agent_id,
            created_by=membership.user_id,
        )
    except (
        EvaluationNotFoundError,
        EvaluationConflictError,
        EvaluationValidationError,
    ) as exc:
        await db.rollback()
        raise _evaluation_http_error(exc) from None


@router.get(
    "/runs",
    response_model=list[EvaluationRunResponse],
)
async def list_organization_evaluation_runs(
    organization_id: UUID,
    response: Response,
    task_set_id: UUID | None = Query(default=None),
    agent_id: UUID | None = Query(default=None),
    cursor: str | None = Query(default=None, max_length=MAX_CURSOR_LENGTH),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """List evaluation runs (newest first)."""

    decoded_cursor = _decode_cursor(cursor)

    runs = await list_runs(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
        agent_id=agent_id,
        cursor=decoded_cursor,
        limit=limit + 1,
        offset=offset,
    )

    page, next_cursor = trim_page(runs, limit=limit)

    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor

    return page


@router.get(
    "/runs/{run_id}",
    response_model=EvaluationRunDetailResponse,
)
async def get_organization_evaluation_run(
    organization_id: UUID,
    run_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve a run together with its per-case results."""

    run = await get_run(
        db,
        organization_id=organization_id,
        run_id=run_id,
    )

    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evaluation run not found.",
        )

    results = await list_results(
        db,
        organization_id=organization_id,
        run_id=run_id,
    )

    return EvaluationRunDetailResponse(
        **EvaluationRunResponse.model_validate(run).model_dump(),
        results=[
            EvaluationResultResponse.model_validate(result)
            for result in results
        ],
    )


@router.post(
    "/results/{result_id}/review",
    response_model=EvaluationResultResponse,
)
async def review_organization_evaluation_result(
    organization_id: UUID,
    result_id: UUID,
    review: EvaluationReviewRequest,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Record a human review for one result.

    The human verdict is stored separately from the automated score and never
    overwrites it.
    """

    try:
        return await review_result(
            db,
            organization_id=organization_id,
            result_id=result_id,
            reviewed_by=membership.user_id,
            passed=review.passed,
            notes=review.notes,
        )
    except EvaluationNotFoundError as exc:
        await db.rollback()
        raise _evaluation_http_error(exc) from None


@router.get(
    "/metrics",
    response_model=EvaluationMetricsResponse,
)
async def get_organization_evaluation_metrics(
    organization_id: UUID,
    task_set_id: UUID | None = Query(default=None),
    agent_id: UUID | None = Query(default=None),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Return aggregate evaluation metrics computed from persisted runs."""

    metrics = await compute_metrics(
        db,
        organization_id=organization_id,
        task_set_id=task_set_id,
        agent_id=agent_id,
    )

    return EvaluationMetricsResponse(
        runs=metrics.runs,
        completed_runs=metrics.completed_runs,
        total_results=metrics.total_results,
        passed=metrics.passed,
        failed=metrics.failed,
        undetermined=metrics.undetermined,
        pass_rate=metrics.pass_rate,
        human_reviewed=metrics.human_reviewed,
        human_passed=metrics.human_passed,
    )
