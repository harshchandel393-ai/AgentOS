from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_capability
from app.core.rate_limit import EXECUTION_SCOPE, user_rate_limit
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.schemas.authorize import (
    AuthorizationRequest,
    AuthorizationResponse,
)
from app.services.execution_service.authorize import (
    authorize_tool_request,
)
from app.services.execution_service.resources import (
    ExecutionResourceConflictError,
    ExecutionResourceNotFoundError,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/authorize",
    tags=["Authorization"],
)


@router.post(
    "",
    response_model=AuthorizationResponse,
)
async def authorize_request(
    organization_id: UUID,
    authorization_data: AuthorizationRequest,
    _rate_limit: None = Depends(user_rate_limit(EXECUTION_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.RUN_AGENTS)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Evaluate a hypothetical request against current grants and policies.

    This is an authorization simulator: it returns the decision that the
    execution gateway *would* make, without executing the tool, creating an
    execution or approval, or writing an audit record. The response is always
    ``200 OK`` including for ``deny`` outcomes, because the query itself
    succeeded. Nothing is persisted.
    """

    try:
        result = await authorize_tool_request(
            db,
            organization_id=organization_id,
            agent_id=authorization_data.agent_id,
            tool_id=authorization_data.tool_id,
            action=authorization_data.action,
            resource=authorization_data.resource,
            arguments=authorization_data.arguments,
        )
    except ExecutionResourceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from None
    except ExecutionResourceConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The authorization request is invalid.",
        ) from exc

    return AuthorizationResponse(
        decision=result.decision,
        reason=result.reason,
        dry_run=True,
        rule_id=result.rule_id,
        agent_id=result.agent_id,
        tool_id=result.tool_id,
        action=result.action,
        resource=result.resource,
    )
