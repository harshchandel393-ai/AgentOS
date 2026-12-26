from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_organization_membership,
    get_current_user,
)
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.schemas.policies import (
    PolicyCreate,
    PolicyResponse,
    PolicyUpdate,
)
from app.services.policy_service import (
    create_policy,
    get_policy,
    list_policies,
    update_policy,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/policies",
    tags=["Policy Management"],
)


def require_policy_admin(
    membership: OrganizationMembership,
) -> None:
    if membership.role not in {"owner", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization owners and admins can modify policies.",
        )


@router.post(
    "",
    response_model=PolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_policy(
    organization_id: UUID,
    policy_data: PolicyCreate,
    current_user: User = Depends(get_current_user),
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
    db: AsyncSession = Depends(get_db),
):
    require_policy_admin(membership)

    try:
        return await create_policy(
            db=db,
            organization_id=organization_id,
            user_id=current_user.id,
            policy_data=policy_data,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A policy with this name already exists.",
        ) from None


@router.get(
    "",
    response_model=list[PolicyResponse],
)
async def get_organization_policies(
    organization_id: UUID,
    active_only: bool = False,
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
    db: AsyncSession = Depends(get_db),
):
    return await list_policies(
        db=db,
        organization_id=organization_id,
        active_only=active_only,
    )


@router.get(
    "/{policy_id}",
    response_model=PolicyResponse,
)
async def get_policy_details(
    organization_id: UUID,
    policy_id: UUID,
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
    db: AsyncSession = Depends(get_db),
):
    policy = await get_policy(
        db=db,
        organization_id=organization_id,
        policy_id=policy_id,
    )

    if policy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Policy not found.",
        )

    return policy


@router.patch(
    "/{policy_id}",
    response_model=PolicyResponse,
)
async def modify_policy(
    organization_id: UUID,
    policy_id: UUID,
    policy_data: PolicyUpdate,
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
    db: AsyncSession = Depends(get_db),
):
    require_policy_admin(membership)

    policy = await get_policy(
        db=db,
        organization_id=organization_id,
        policy_id=policy_id,
    )

    if policy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Policy not found.",
        )

    try:
        return await update_policy(
            db=db,
            policy=policy,
            policy_data=policy_data,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A policy with this name already exists.",
        ) from None
