
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_organization_membership,
    get_current_user,
)
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.schemas.permissions import (
    PermissionGrantCreate,
    PermissionGrantResponse,
)
from app.services.permission_service import (
    create_permission_grant,
    get_permission_grant,
    list_permission_grants,
    revoke_permission_grant,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/permissions",
    tags=["Permission Management"],
)


def require_permission_admin(
    membership: OrganizationMembership,
) -> None:
    if membership.role not in {"owner", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization owners and admins can modify permissions.",
        )


@router.post(
    "",
    response_model=PermissionGrantResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_grant(
    organization_id: UUID,
    grant_data: PermissionGrantCreate,
    current_user: User = Depends(get_current_user),
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
    db: AsyncSession = Depends(get_db),
):
    require_permission_admin(membership)

    try:
        return await create_permission_grant(
            db=db,
            organization_id=organization_id,
            user_id=current_user.id,
            grant_data=grant_data,
        )
    except ValueError as exc:
        error = str(exc)

        if error in {"active_agent_not_found", "active_tool_not_found"}:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Active agent or tool not found in this organization.",
            ) from None

        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=error,
        ) from None


@router.get(
    "",
    response_model=list[PermissionGrantResponse],
)
async def get_permission_grants(
    organization_id: UUID,
    agent_id: UUID | None = Query(default=None),
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
    db: AsyncSession = Depends(get_db),
):
    return await list_permission_grants(
        db=db,
        organization_id=organization_id,
        agent_id=agent_id,
    )


@router.delete(
    "/{grant_id}",
    response_model=PermissionGrantResponse,
)
async def revoke_grant(
    organization_id: UUID,
    grant_id: UUID,
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
    db: AsyncSession = Depends(get_db),
):
    require_permission_admin(membership)

    grant = await get_permission_grant(
        db=db,
        organization_id=organization_id,
        grant_id=grant_id,
    )

    if grant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Permission grant not found.",
        )

    return await revoke_permission_grant(
        db=db,
        grant=grant,
    )
