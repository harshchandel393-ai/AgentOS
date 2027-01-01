from datetime import datetime
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Response,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_organization_admin,
    require_capability,
)
from app.core.pagination import (
    MAX_CURSOR_LENGTH,
    InvalidCursorError,
    decode_cursor,
    trim_page,
)
from app.core.rate_limit import EXECUTION_SCOPE, user_rate_limit
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.models.tool_execution import ToolExecution
from app.schemas.executions import (
    ExecutionContinuationRequest,
    ExecutionStatus,
    StaleExecutionRecoveryResponse,
    ToolExecutionRequest,
    ToolExecutionResponse,
)
from app.services.execution_service.gateway import (
    ExecutionGatewayConflictError,
    ExecutionGatewayError,
    ExecutionGatewayForbiddenError,
    ExecutionGatewayNotFoundError,
    ExecutionGatewayValidationError,
    continue_approved_execution,
    execute_tool_request,
    get_execution,
    list_executions,
    recover_stale_executions,
)
from app.services.execution_service.resources import (
    ExecutionResourceConflictError,
    ExecutionResourceNotFoundError,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/executions",
    tags=["Tool Execution"],
)


def _response_status(execution: ToolExecution) -> int:
    """Map a resulting execution to an appropriate HTTP status code."""

    if execution.permission_decision == "deny" or execution.status == "blocked":
        return status.HTTP_403_FORBIDDEN

    if execution.status == "awaiting_approval":
        return status.HTTP_202_ACCEPTED

    return status.HTTP_200_OK


def _http_exception(exc: Exception) -> HTTPException:
    """Translate a service-layer failure into a safe HTTP error."""

    if isinstance(exc, ExecutionResourceNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent or tool not found in this organization.",
        )

    if isinstance(exc, ExecutionResourceConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The agent or tool is not available for execution.",
        )

    if isinstance(exc, ExecutionGatewayNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )

    if isinstance(exc, ExecutionGatewayForbiddenError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        )

    if isinstance(exc, ExecutionGatewayValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )

    if isinstance(exc, ExecutionGatewayConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )

    if isinstance(exc, (ValueError, TypeError)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The execution request is invalid.",
        )

    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="The execution request could not be processed.",
    )


@router.post(
    "",
    response_model=ToolExecutionResponse,
)
async def create_execution(
    organization_id: UUID,
    execution_data: ToolExecutionRequest,
    response: Response,
    _rate_limit: None = Depends(user_rate_limit(EXECUTION_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        execution = await execute_tool_request(
            db,
            organization_id=organization_id,
            requested_by=membership.user_id,
            payload=execution_data,
        )
    except ExecutionGatewayError as exc:
        await db.rollback()
        raise _http_exception(exc) from None
    except ExecutionResourceNotFoundError as exc:
        await db.rollback()
        raise _http_exception(exc) from None
    except ExecutionResourceConflictError as exc:
        await db.rollback()
        raise _http_exception(exc) from None
    except (ValueError, TypeError) as exc:
        await db.rollback()
        raise _http_exception(exc) from None

    response.status_code = _response_status(execution)
    return execution


@router.get(
    "",
    response_model=list[ToolExecutionResponse],
)
async def list_organization_executions(
    organization_id: UUID,
    response: Response,
    execution_status: ExecutionStatus | None = Query(
        default=None,
        alias="status",
    ),
    agent_id: UUID | None = Query(default=None),
    tool_id: UUID | None = Query(default=None),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    cursor: str | None = Query(default=None, max_length=MAX_CURSOR_LENGTH),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """List organization executions with filters and stable ordering.

    Results are ordered by ``created_at`` then ``id`` (both descending), a
    total order that keeps pagination deterministic even when many rows share
    a timestamp. Pages can be requested with the legacy ``offset`` or with the
    opaque ``cursor`` echoed back in the ``X-Next-Cursor`` response header.
    ``offset`` is ignored when ``cursor`` is supplied.

    The response body remains a plain list for backward compatibility; when
    more rows exist the ``X-Next-Cursor`` header carries the cursor for the
    next page.
    """

    decoded_cursor = None

    if cursor is not None:
        try:
            decoded_cursor = decode_cursor(cursor)
        except InvalidCursorError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The pagination cursor is invalid.",
            ) from exc

    executions = await list_executions(
        db,
        organization_id=organization_id,
        status=execution_status,
        agent_id=agent_id,
        tool_id=tool_id,
        created_after=created_after,
        created_before=created_before,
        cursor=decoded_cursor,
        limit=limit + 1,
        offset=offset,
    )

    page, next_cursor = trim_page(executions, limit=limit)

    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor

    return page


@router.post(
    "/recover-stale",
    response_model=StaleExecutionRecoveryResponse,
)
async def recover_stale_organization_executions(
    organization_id: UUID,
    older_than_seconds: int = Query(default=900, ge=60, le=86_400),
    limit: int = Query(default=100, ge=1, le=500),
    membership: OrganizationMembership = Depends(
        get_current_organization_admin
    ),
    db: AsyncSession = Depends(get_db),
):
    """Fail executions stuck in ``running`` past the stale timeout.

    Restricted to organization owners and admins. Safe to invoke repeatedly:
    only executions still ``running`` and older than the timeout are
    transitioned.
    """

    try:
        recovered = await recover_stale_executions(
            db,
            organization_id=organization_id,
            actor_id=membership.user_id,
            older_than_seconds=older_than_seconds,
            limit=limit,
        )
    except (ValueError, TypeError) as exc:
        await db.rollback()
        raise _http_exception(exc) from None

    return StaleExecutionRecoveryResponse(
        recovered_count=len(recovered),
        executions=[
            ToolExecutionResponse.model_validate(execution)
            for execution in recovered
        ],
    )


@router.get(
    "/{execution_id}",
    response_model=ToolExecutionResponse,
)
async def get_execution_status(
    organization_id: UUID,
    execution_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    execution = await get_execution(
        db,
        organization_id=organization_id,
        execution_id=execution_id,
    )

    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Execution not found.",
        )

    return execution


@router.post(
    "/{execution_id}/continue",
    response_model=ToolExecutionResponse,
)
async def continue_execution(
    organization_id: UUID,
    execution_id: UUID,
    continuation_data: ExecutionContinuationRequest,
    response: Response,
    _rate_limit: None = Depends(user_rate_limit(EXECUTION_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        execution = await continue_approved_execution(
            db,
            organization_id=organization_id,
            execution_id=execution_id,
            actor_id=membership.user_id,
            arguments=continuation_data.arguments,
        )
    except ExecutionGatewayError as exc:
        await db.rollback()
        raise _http_exception(exc) from None
    except ExecutionResourceNotFoundError as exc:
        await db.rollback()
        raise _http_exception(exc) from None
    except ExecutionResourceConflictError as exc:
        await db.rollback()
        raise _http_exception(exc) from None
    except (ValueError, TypeError) as exc:
        await db.rollback()
        raise _http_exception(exc) from None

    response.status_code = _response_status(execution)
    return execution
