from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ApprovalStatus = Literal[
    "pending",
    "approved",
    "rejected",
    "expired",
    "revoked",
    "consumed",
]


class ApprovalReview(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    comment: str | None = Field(default=None, max_length=2000)
    # Optional argument fingerprint echoed back by the reviewer. When
    # supplied it must match the approval's stored ``args_hash`` so a decision
    # can never be applied to different content than what was previewed.
    args_hash: str | None = Field(default=None, min_length=64, max_length=64)


class ApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    execution_id: UUID
    tool_call_id: UUID | None
    args_hash: str | None
    requested_by: UUID
    reviewed_by: UUID | None
    status: ApprovalStatus
    review_comment: str | None
    expires_at: datetime
    reviewed_at: datetime | None
    consumed_at: datetime | None
    created_at: datetime
