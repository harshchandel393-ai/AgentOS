import math
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_event import AuditEvent
from app.models.organization_membership import OrganizationMembership

ALLOWED_EVENT_TYPES = frozenset(
    {
        "tool_execution.requested",
        "tool_execution.blocked",
        "tool_execution.awaiting_approval",
        "tool_execution.started",
        "tool_execution.approval_continued",
        "tool_execution.succeeded",
        "tool_execution.failed",
        "approval.requested",
        "approval.approved",
        "approval.rejected",
        "approval.expired",
        "permission.denied",
        "policy.created",
        "policy.updated",
        "permission_grant.created",
        "permission_grant.revoked",
        "agent.created",
        "agent.updated",
        "agent.deleted",
        "tool.created",
        "tool.updated",
        "tool.deleted",
    }
)

ALLOWED_TARGET_TYPES = frozenset(
    {
        "agent",
        "tool",
        "permission_grant",
        "policy",
        "tool_execution",
        "approval_request",
        "organization",
        "user",
    }
)

ALLOWED_OUTCOMES = frozenset(
    {"success", "failure", "denied", "pending"}
)

ALLOWED_METADATA_KEYS = frozenset(
    {
        "action",
        "status",
        "permission_decision",
        "reason_code",
        "error_code",
        "duration_ms",
        "tool_name",
        "agent_name",
        "execution_id",
        "approval_id",
        "policy_id",
        "grant_id",
        "correlation_id",
    }
)

METADATA_STRING_PATTERN = re.compile(r"^[a-zA-Z0-9_.:/@-]+$")
MAX_METADATA_FIELDS = 20
MAX_METADATA_STRING_LENGTH = 200
MAX_TARGET_ID_LENGTH = 100


def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if metadata is None:
        return {}

    if not isinstance(metadata, dict):
        raise TypeError("Audit metadata must be a dictionary.")

    if len(metadata) > MAX_METADATA_FIELDS:
        raise ValueError("Too many audit metadata fields.")

    sanitized: dict[str, Any] = {}

    for key, value in metadata.items():
        if not isinstance(key, str) or key not in ALLOWED_METADATA_KEYS:
            raise ValueError(f"Unsupported audit metadata field: {key!r}")

        if isinstance(value, str):
            if len(value) > MAX_METADATA_STRING_LENGTH:
                raise ValueError(f"Audit metadata field is too long: {key}")
            if not METADATA_STRING_PATTERN.fullmatch(value):
                raise ValueError(f"Invalid audit metadata string: {key}")
            sanitized[key] = value
        elif isinstance(value, (bool, int)):
            sanitized[key] = value
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"Invalid numeric audit metadata: {key}")
            sanitized[key] = value
        elif value is None:
            sanitized[key] = None
        else:
            raise ValueError(f"Unsupported audit metadata value: {key}")

    return sanitized


async def record_audit_event(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    event_type: str,
    target_type: str,
    target_id: str | None,
    outcome: str,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    if event_type not in ALLOWED_EVENT_TYPES:
        raise ValueError("Unsupported audit event type.")

    if target_type not in ALLOWED_TARGET_TYPES:
        raise ValueError("Unsupported audit target type.")

    if outcome not in ALLOWED_OUTCOMES:
        raise ValueError("Unsupported audit outcome.")

    if target_id is not None:
        if not isinstance(target_id, str):
            raise TypeError("Audit target ID must be a string.")
        if len(target_id) > MAX_TARGET_ID_LENGTH:
            raise ValueError("Audit target ID is too long.")

    if actor_id is not None:
        membership = await session.scalar(
            select(OrganizationMembership.id).where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.user_id == actor_id,
                OrganizationMembership.is_active.is_(True),
            )
        )

        if membership is None:
            raise PermissionError(
                "Audit actor must have an active organization membership."
            )

    event = AuditEvent(
        organization_id=organization_id,
        actor_id=actor_id,
        event_type=event_type,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        event_metadata=_sanitize_metadata(metadata),
    )

    session.add(event)
    await session.flush()

    return event
