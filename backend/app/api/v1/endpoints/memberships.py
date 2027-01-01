from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_capability
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.schemas.memberships import (
    MemberInvite,
    MemberResponse,
    MemberRoleUpdate,
)
from app.services.membership_service import (
    MembershipConflictError,
    MembershipForbiddenError,
    MembershipNotFoundError,
    change_member_role,
    invite_member,
    list_members,
    remove_member,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/members",
    tags=["Membership Management"],
)

_MEMBERSHIP_ERRORS = (
    MembershipNotFoundError,
    MembershipForbiddenError,
    MembershipConflictError,
)


def _member_response(
    membership: OrganizationMembership,
    user: User,
) -> MemberResponse:
    return MemberResponse(
        id=membership.id,
        organization_id=membership.organization_id,
        user_id=membership.user_id,
        email=user.email,
        full_name=user.full_name,
        role=membership.role,
        is_active=membership.is_active,
        joined_at=membership.joined_at,
        created_at=membership.created_at,
    )


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, MembershipNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )

    if isinstance(exc, MembershipForbiddenError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        )

    if isinstance(exc, MembershipConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )

    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="The membership request could not be processed.",
    )


@router.get(
    "",
    response_model=list[MemberResponse],
)
async def get_organization_members(
    organization_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    members = await list_members(db, organization_id=organization_id)
    return [_member_response(member, user) for member, user in members]


@router.post(
    "",
    response_model=MemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_organization_member(
    organization_id: UUID,
    invite: MemberInvite,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.MANAGE_MEMBERS)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        new_membership, user = await invite_member(
            db,
            organization_id=organization_id,
            actor=membership,
            email=invite.email,
            role=invite.role,
        )
    except _MEMBERSHIP_ERRORS as exc:
        await db.rollback()
        raise _http_error(exc) from None
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The user is already a member of this organization.",
        ) from None

    return _member_response(new_membership, user)


@router.patch(
    "/{membership_id}",
    response_model=MemberResponse,
)
async def update_organization_member_role(
    organization_id: UUID,
    membership_id: UUID,
    role_update: MemberRoleUpdate,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.MANAGE_MEMBERS)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        updated = await change_member_role(
            db,
            organization_id=organization_id,
            actor=membership,
            membership_id=membership_id,
            new_role=role_update.role,
        )
    except _MEMBERSHIP_ERRORS as exc:
        await db.rollback()
        raise _http_error(exc) from None

    user = await db.scalar(
        select(User).where(User.id == updated.user_id)
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Membership user not found.",
        )

    return _member_response(updated, user)


@router.delete(
    "/{membership_id}",
    response_model=MemberResponse,
)
async def remove_organization_member(
    organization_id: UUID,
    membership_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.MANAGE_MEMBERS)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        removed, user = await remove_member(
            db,
            organization_id=organization_id,
            actor=membership,
            membership_id=membership_id,
        )
    except _MEMBERSHIP_ERRORS as exc:
        await db.rollback()
        raise _http_error(exc) from None

    return _member_response(removed, user)
