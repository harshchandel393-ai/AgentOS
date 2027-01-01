from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db, set_organization_context
from app.core.rbac import ADMIN_ROLES, Capability, has_capability
from app.core.security import decode_access_token
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing authentication token.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise unauthorized

    try:
        payload = decode_access_token(credentials.credentials)
        subject = payload.get("sub")

        if not subject:
            raise unauthorized

        user_id = UUID(subject)

    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise unauthorized from None

    user = await db.scalar(
        select(User).where(User.id == user_id)
    )

    if user is None or not user.is_active:
        raise unauthorized

    return user

from app.models.organization_membership import OrganizationMembership


async def get_current_organization_membership(
    organization_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrganizationMembership:
    membership = await db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == current_user.id,
            OrganizationMembership.is_active.is_(True),
        )
    )

    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found or access denied.",
        )

    # Bind the connection to this tenant so the row-level-security policies
    # apply for the remainder of the request (no-op unless RLS_ENABLED).
    await set_organization_context(db, organization_id)

    return membership


async def get_current_organization_admin(
    membership: OrganizationMembership = Depends(
        get_current_organization_membership
    ),
) -> OrganizationMembership:
    """Require an active organization owner or admin membership.

    Used by administrative endpoints (audit log access, security events,
    stale-execution recovery). Non-privileged members receive 403 without
    leaking whether the target resource exists.
    """

    if membership.role not in ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This action requires organization owner or admin access.",
        )

    return membership


def require_capability(capability: Capability):
    """Build a dependency that requires the given role-matrix capability.

    The returned dependency resolves the caller's organization membership and
    rejects the request with 403 when the caller's role does not grant
    ``capability`` (Blueprint §6.2). It also performs the tenant context
    binding, because it depends on ``get_current_organization_membership``.
    """

    async def dependency(
        membership: OrganizationMembership = Depends(
            get_current_organization_membership
        ),
    ) -> OrganizationMembership:
        if not has_capability(membership.role, capability):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Your organization role does not permit this action."
                ),
            )

        return membership

    return dependency
