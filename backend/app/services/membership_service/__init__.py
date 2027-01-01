"""Organization membership management.

Authorization model
-------------------
* Listing members is available to any active organization member.
* Member management (inviting, changing roles, removing) requires the
  ``manage_members`` capability, which the role matrix (Blueprint §6.2) grants
  to ``owner`` and ``admin``.
* Management is escalation-proof: an actor may only assign roles and only
  modify memberships that sit strictly *below* its own privilege level
  (:func:`app.core.rbac.outranks`). An ``admin`` can therefore never create,
  promote or remove an ``admin``/``owner``; only an ``owner`` can.
* ``owner`` memberships are protected: they cannot be demoted or removed
  through the API, so an organization can never lose its owner.
* An actor can never change or remove their own membership, preventing
  accidental self-lockout and privilege confusion.
* Every change is organization-scoped (no cross-tenant access) and audited.
"""

from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import (
    ALL_ROLES,
    INVITABLE_ROLES,
    ROLE_OWNER,
    Capability,
    has_capability,
    outranks,
)
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.services.audit_service import record_audit_event


class MembershipError(Exception):
    """Base exception for membership management failures."""


class MembershipNotFoundError(MembershipError):
    """Raised when a membership or target user cannot be found."""


class MembershipConflictError(MembershipError):
    """Raised when a membership change conflicts with existing state."""


class MembershipForbiddenError(MembershipError):
    """Raised when the actor may not perform the requested change."""


def _require_manager(actor: OrganizationMembership) -> None:
    if not has_capability(actor.role, Capability.MANAGE_MEMBERS):
        raise MembershipForbiddenError(
            "Your organization role does not permit member management."
        )


async def list_user_memberships(
    db: AsyncSession,
    *,
    user_id: UUID,
) -> list[tuple[Organization, OrganizationMembership]]:
    """Return the active organizations a user belongs to, with their role.

    Only active memberships in active organizations are returned. Used to
    power organization discovery for authenticated clients; ordering is
    deterministic (oldest membership first) so the UI shows a stable list.
    """

    result = await db.execute(
        select(Organization, OrganizationMembership)
        .join(
            Organization,
            Organization.id == OrganizationMembership.organization_id,
        )
        .where(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.is_active.is_(True),
            Organization.is_active.is_(True),
        )
        .order_by(
            OrganizationMembership.created_at.asc(),
            OrganizationMembership.id.asc(),
        )
    )

    return list(result.all())


async def list_members(
    db: AsyncSession,
    *,
    organization_id: UUID,
) -> list[tuple[OrganizationMembership, User]]:
    """Return organization memberships joined with their user records."""

    result = await db.execute(
        select(OrganizationMembership, User)
        .join(User, User.id == OrganizationMembership.user_id)
        .where(OrganizationMembership.organization_id == organization_id)
        .order_by(
            OrganizationMembership.created_at.asc(),
            OrganizationMembership.id.asc(),
        )
    )

    return [(membership, user) for membership, user in result.all()]


async def _load_membership(
    db: AsyncSession,
    *,
    organization_id: UUID,
    membership_id: UUID,
) -> OrganizationMembership | None:
    return await db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.id == membership_id,
            OrganizationMembership.organization_id == organization_id,
        )
    )


async def invite_member(
    db: AsyncSession,
    *,
    organization_id: UUID,
    actor: OrganizationMembership,
    email: str,
    role: str,
) -> tuple[OrganizationMembership, User]:
    """Add an existing user to the organization with the given role."""

    _require_manager(actor)

    if role not in INVITABLE_ROLES:
        raise MembershipConflictError("Unsupported invitation role.")

    if not outranks(actor.role, role):
        raise MembershipForbiddenError(
            "You cannot grant a role at or above your own role."
        )

    user = await db.scalar(select(User).where(func.lower(User.email) == email.lower()))

    if user is None:
        raise MembershipNotFoundError("No registered user matches that email address.")

    existing = await db.scalar(
        select(OrganizationMembership.id).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user.id,
        )
    )

    if existing is not None:
        raise MembershipConflictError(
            "The user is already a member of this organization."
        )

    membership = OrganizationMembership(
        organization_id=organization_id,
        user_id=user.id,
        role=role,
        is_active=True,
    )

    try:
        db.add(membership)
        await db.flush()

        await record_audit_event(
            db,
            organization_id=organization_id,
            actor_id=actor.user_id,
            event_type="membership.created",
            target_type="organization_membership",
            target_id=str(membership.id),
            outcome="success",
            metadata={
                "role": role,
                "member_user_id": str(user.id),
            },
        )

        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await db.refresh(membership)
    return membership, user


async def change_member_role(
    db: AsyncSession,
    *,
    organization_id: UUID,
    actor: OrganizationMembership,
    membership_id: UUID,
    new_role: str,
) -> OrganizationMembership:
    """Change a member's role. Owner-only (``manage_members``)."""

    _require_manager(actor)

    if new_role not in ALL_ROLES:
        raise MembershipConflictError("Unsupported role.")

    membership = await _load_membership(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
    )

    if membership is None:
        raise MembershipNotFoundError("Membership not found.")

    if membership.role == ROLE_OWNER:
        raise MembershipForbiddenError("The organization owner cannot be demoted.")

    if membership.user_id == actor.user_id:
        raise MembershipForbiddenError("You cannot change your own role.")

    if not outranks(actor.role, membership.role):
        raise MembershipForbiddenError(
            "You cannot change the role of a member at or above your own role."
        )

    if not outranks(actor.role, new_role):
        raise MembershipForbiddenError(
            "You cannot grant a role at or above your own role."
        )

    previous_role = membership.role

    if previous_role == new_role:
        return membership

    membership.role = new_role

    try:
        await record_audit_event(
            db,
            organization_id=organization_id,
            actor_id=actor.user_id,
            event_type="membership.role_changed",
            target_type="organization_membership",
            target_id=str(membership.id),
            outcome="success",
            metadata={
                "role": new_role,
                "previous_role": previous_role,
                "member_user_id": str(membership.user_id),
            },
        )

        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await db.refresh(membership)
    return membership


async def remove_member(
    db: AsyncSession,
    *,
    organization_id: UUID,
    actor: OrganizationMembership,
    membership_id: UUID,
) -> tuple[OrganizationMembership, User]:
    """Remove a member from the organization."""

    _require_manager(actor)

    membership = await _load_membership(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
    )

    if membership is None:
        raise MembershipNotFoundError("Membership not found.")

    if membership.role == ROLE_OWNER:
        raise MembershipForbiddenError("The organization owner cannot be removed.")

    if membership.user_id == actor.user_id:
        raise MembershipForbiddenError("You cannot remove yourself.")

    if not outranks(actor.role, membership.role):
        raise MembershipForbiddenError(
            "You cannot remove a member at or above your own role."
        )

    user = await db.scalar(select(User).where(User.id == membership.user_id))

    if user is None:
        raise MembershipNotFoundError("Membership user not found.")

    try:
        await record_audit_event(
            db,
            organization_id=organization_id,
            actor_id=actor.user_id,
            event_type="membership.removed",
            target_type="organization_membership",
            target_id=str(membership.id),
            outcome="success",
            metadata={
                "role": membership.role,
                "member_user_id": str(membership.user_id),
            },
        )

        await db.execute(
            delete(OrganizationMembership).where(
                OrganizationMembership.id == membership.id,
                OrganizationMembership.organization_id == organization_id,
            )
        )

        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return membership, user
