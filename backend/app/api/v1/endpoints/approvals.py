from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_capability
from app.core.rate_limit import APPROVAL_SCOPE, user_rate_limit
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.schemas.approvals import ApprovalResponse, ApprovalReview
from app.services.approval_service import (
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalNotFoundError,
    get_approval_request,
    list_approval_requests,
    review_approval_request,
    revoke_approval_request,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/approvals",
    tags=["Approval Management"],
)


@router.get(
    "",
    response_model=list[ApprovalResponse],
)
async def get_organization_approvals(
    organization_id: UUID,
    approval_status: Literal[
        "pending", "approved", "rejected", "expired", "revoked", "consumed"
    ] | None = Query(default=None, alias="status"),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    return await list_approval_requests(
        db=db,
        organization_id=organization_id,
        status_filter=approval_status,
    )


@router.get(
    "/{approval_id}",
    response_model=ApprovalResponse,
)
async def get_approval_details(
    organization_id: UUID,
    approval_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    approval = await get_approval_request(
        db=db,
        organization_id=organization_id,
        approval_id=approval_id,
    )

    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found.",
        )

    return approval


async def review_approval(
    *,
    organization_id: UUID,
    approval_id: UUID,
    review_data: ApprovalReview,
    decision: Literal["approved", "rejected"],
    current_user_id: UUID,
    membership: OrganizationMembership,
    db: AsyncSession,
):
    try:
        approval = await review_approval_request(
            db=db,
            organization_id=organization_id,
            approval_id=approval_id,
            reviewer_id=current_user_id,
            decision=decision,
            comment=review_data.comment,
            args_hash=review_data.args_hash,
        )
        await db.commit()
        return approval
    except ApprovalNotFoundError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found.",
        ) from None
    except ApprovalForbiddenError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from None
    except ApprovalConflictError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    except Exception:
        await db.rollback()
        raise


@router.post(
    "/{approval_id}/approve",
    response_model=ApprovalResponse,
)
async def approve_approval_request(
    organization_id: UUID,
    approval_id: UUID,
    review_data: ApprovalReview,
    _rate_limit: None = Depends(user_rate_limit(APPROVAL_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.DECIDE_APPROVALS)
    ),
    db: AsyncSession = Depends(get_db),
):
    return await review_approval(
        organization_id=organization_id,
        approval_id=approval_id,
        review_data=review_data,
        decision="approved",
        current_user_id=membership.user_id,
        membership=membership,
        db=db,
    )


@router.post(
    "/{approval_id}/reject",
    response_model=ApprovalResponse,
)
async def reject_approval_request(
    organization_id: UUID,
    approval_id: UUID,
    review_data: ApprovalReview,
    _rate_limit: None = Depends(user_rate_limit(APPROVAL_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.DECIDE_APPROVALS)
    ),
    db: AsyncSession = Depends(get_db),
):
    return await review_approval(
        organization_id=organization_id,
        approval_id=approval_id,
        review_data=review_data,
        decision="rejected",
        current_user_id=membership.user_id,
        membership=membership,
        db=db,
    )


@router.post(
    "/{approval_id}/revoke",
    response_model=ApprovalResponse,
)
async def revoke_approval(
    organization_id: UUID,
    approval_id: UUID,
    review_data: ApprovalReview,
    _rate_limit: None = Depends(user_rate_limit(APPROVAL_SCOPE)),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.DECIDE_APPROVALS)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        approval = await revoke_approval_request(
            db=db,
            organization_id=organization_id,
            approval_id=approval_id,
            actor_id=membership.user_id,
            comment=review_data.comment,
        )
        await db.commit()
        return approval
    except ApprovalNotFoundError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found.",
        ) from None
    except ApprovalForbiddenError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from None
    except ApprovalConflictError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    except Exception:
        await db.rollback()
        raise
