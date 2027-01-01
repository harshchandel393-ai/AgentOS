from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

MembershipRole = Literal["owner", "admin", "approver", "developer", "viewer"]

#: Roles an owner may assign when adding a member. ``owner`` is reserved for
#: the organization's founding membership and is never assigned through the API.
InvitableRole = Literal["admin", "approver", "developer", "viewer"]


class MemberResponse(BaseModel):
    """Safe, client-facing view of an organization membership."""

    id: UUID
    organization_id: UUID
    user_id: UUID
    email: EmailStr
    full_name: str
    role: MembershipRole
    is_active: bool
    joined_at: datetime
    created_at: datetime


class MemberInvite(BaseModel):
    """Add an existing user to the organization by email.

    The platform has no outbound invitation/email infrastructure, so the
    target user must already have a registered account. This keeps the flow
    secure: a membership can never be created for an arbitrary address.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: EmailStr
    role: InvitableRole = Field(default="viewer")


class MemberRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: MembershipRole
