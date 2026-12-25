from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

PermissionEffect = Literal["allow", "require_approval", "deny"]


class PermissionGrantCreate(BaseModel):
    agent_id: UUID
    tool_name: str = Field(min_length=1, max_length=150)
    action: str = Field(min_length=1, max_length=100)
    resource_pattern: str = Field(min_length=1, max_length=500)
    effect: PermissionEffect
    expires_at: datetime | None = None


class PermissionGrantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    agent_id: UUID
    tool_name: str
    action: str
    resource_pattern: str
    effect: PermissionEffect
    expires_at: datetime | None
    revoked_at: datetime | None
    created_by: UUID
    created_at: datetime
