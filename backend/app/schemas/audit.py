from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

AuditOutcome = Literal["success", "failure", "denied", "pending"]


class AuditEventResponse(BaseModel):
    """Safe, client-facing view of an audit event.

    Audit metadata is sanitized at write time by the audit service, so only
    allowlisted, non-sensitive keys and scalar values are ever present.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    actor_id: UUID | None
    event_type: str
    target_type: str
    target_id: str | None
    outcome: AuditOutcome
    event_metadata: dict[str, Any]
    created_at: datetime
