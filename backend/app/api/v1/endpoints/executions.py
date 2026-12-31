from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_organization_membership
from app.models.organization_membership import OrganizationMembership
from app.models.tool_execution import ToolExecution
from app.schemas.executions import (
    ExecutionContinuationRequest,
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
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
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
    "/{execution_id}",
    response_model=ToolExecutionResponse,
)
async def get_execution_status(
    organization_id: UUID,
    execution_id: UUID,
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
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
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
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
