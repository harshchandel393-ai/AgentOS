import hashlib
import json
import math
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_, select, text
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
        "approval.revoked",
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
        "membership.created",
        "membership.role_changed",
        "membership.removed",
        "conversation.created",
        "conversation.archived",
        "task.created",
        "task.started",
        "task.awaiting_approval",
        "task.resumed",
        "task.succeeded",
        "task.failed",
        "task.cancelled",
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
        "organization_membership",
        "conversation",
        "agent_task",
    }
)

ALLOWED_OUTCOMES = frozenset(
    {"success", "failure", "denied", "pending"}
)

# The subset of audit event types surfaced by the Security Center. These are
# the events an operator needs in order to review denials, approval decisions
# and privilege changes, without the high-volume execution/task lifecycle
# noise.
SECURITY_EVENT_TYPES = frozenset(
    {
        "tool_execution.blocked",
        "tool_execution.failed",
        "approval.requested",
        "approval.approved",
        "approval.rejected",
        "approval.expired",
        "approval.revoked",
        "permission.denied",
        "permission_grant.created",
        "permission_grant.revoked",
        "policy.created",
        "policy.updated",
        "membership.created",
        "membership.role_changed",
        "membership.removed",
    }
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
        "role",
        "previous_role",
        "member_user_id",
        "task_id",
        "conversation_id",
        "iteration",
        "tool_call_count",
        "provider",
        "model",
        "token_count",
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


def _advisory_lock_key(organization_id: uuid.UUID) -> int:
    """Derive a stable 64-bit advisory-lock key from an organization id.

    PostgreSQL advisory locks are keyed by a signed ``bigint``; taking the
    first 8 bytes of the UUID keeps every organization on its own lock while
    permitting the value to round-trip through SQL safely.
    """

    return int.from_bytes(organization_id.bytes[:8], "big", signed=True)


def _canonical_timestamp(value: datetime) -> str:
    """Render a timestamp deterministically for hashing.

    Microsecond precision with an explicit UTC offset makes the value stable
    across the write (Python ``datetime``) and the read (asyncpg round-trip).
    """

    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _canonical_entry(event: AuditEvent) -> str:
    """Serialise the immutable fields of an event as canonical JSON.

    Keys are sorted and whitespace is removed so the same logical event always
    produces the same bytes regardless of insertion order or dict layout.
    """

    payload = {
        "id": str(event.id),
        "organization_id": str(event.organization_id),
        "actor_id": (
            str(event.actor_id) if event.actor_id is not None else None
        ),
        "event_type": event.event_type,
        "target_type": event.target_type,
        "target_id": event.target_id,
        "outcome": event.outcome,
        "metadata": event.event_metadata or {},
        "created_at": _canonical_timestamp(event.created_at),
    }

    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _compute_entry_hash(prev_hash: str | None, event: AuditEvent) -> str:
    """Return ``SHA256(prev_hash || canonical_json(entry))`` (Blueprint §8.4)."""

    material = f"{prev_hash or ''}{_canonical_entry(event)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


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

    # Serialize writers per organization so concurrent transactions cannot
    # fork the chain. The lock is held until the surrounding transaction ends.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": _advisory_lock_key(organization_id)},
    )

    previous = (
        await session.execute(
            select(AuditEvent.chain_sequence, AuditEvent.hash)
            .where(
                AuditEvent.organization_id == organization_id,
                AuditEvent.chain_sequence.is_not(None),
            )
            .order_by(AuditEvent.chain_sequence.desc())
            .limit(1)
        )
    ).first()

    if previous is None:
        chain_sequence = 0
        prev_hash = None
    else:
        chain_sequence = previous.chain_sequence + 1
        prev_hash = previous.hash

    event = AuditEvent(
        id=uuid.uuid4(),
        organization_id=organization_id,
        actor_id=actor_id,
        event_type=event_type,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        event_metadata=_sanitize_metadata(metadata),
        chain_sequence=chain_sequence,
        prev_hash=prev_hash,
        created_at=datetime.now(UTC),
    )
    event.hash = _compute_entry_hash(prev_hash, event)

    session.add(event)
    await session.flush()

    return event


async def list_audit_events(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    event_type: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    cursor: tuple[datetime, uuid.UUID] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AuditEvent]:
    """Return organization-scoped audit events in stable reverse order.

    Ordering is ``created_at`` then ``id`` (descending) so pagination is
    deterministic. When ``cursor`` is supplied, keyset pagination is used and
    ``offset`` is ignored. Callers must authenticate and authorize the
    request; this function performs no authorization of its own.
    """

    query = select(AuditEvent).where(
        AuditEvent.organization_id == organization_id
    )

    if event_type is not None:
        query = query.where(AuditEvent.event_type == event_type)

    if target_type is not None:
        query = query.where(AuditEvent.target_type == target_type)

    if target_id is not None:
        query = query.where(AuditEvent.target_id == target_id)

    if cursor is not None:
        cursor_created_at, cursor_id = cursor
        query = query.where(
            or_(
                AuditEvent.created_at < cursor_created_at,
                and_(
                    AuditEvent.created_at == cursor_created_at,
                    AuditEvent.id < cursor_id,
                ),
            )
        )

    query = query.order_by(
        AuditEvent.created_at.desc(),
        AuditEvent.id.desc(),
    ).limit(limit)

    if cursor is None:
        query = query.offset(offset)

    result = await session.scalars(query)
    return list(result.all())


async def list_security_events(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    event_type: str | None = None,
    outcome: str | None = None,
    cursor: tuple[datetime, uuid.UUID] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AuditEvent]:
    """Return organization-scoped security-relevant audit events.

    Only the curated :data:`SECURITY_EVENT_TYPES` are returned. An explicit
    ``event_type`` narrows the result further and must itself be a member of
    that set; any other value raises ``ValueError`` so callers can map it to a
    client error. Ordering and pagination match :func:`list_audit_events`.
    """

    if event_type is not None and event_type not in SECURITY_EVENT_TYPES:
        raise ValueError("Unsupported security event type.")

    query = select(AuditEvent).where(
        AuditEvent.organization_id == organization_id,
        AuditEvent.event_type.in_(SECURITY_EVENT_TYPES),
    )

    if event_type is not None:
        query = query.where(AuditEvent.event_type == event_type)

    if outcome is not None:
        query = query.where(AuditEvent.outcome == outcome)

    if cursor is not None:
        cursor_created_at, cursor_id = cursor
        query = query.where(
            or_(
                AuditEvent.created_at < cursor_created_at,
                and_(
                    AuditEvent.created_at == cursor_created_at,
                    AuditEvent.id < cursor_id,
                ),
            )
        )

    query = query.order_by(
        AuditEvent.created_at.desc(),
        AuditEvent.id.desc(),
    ).limit(limit)

    if cursor is None:
        query = query.offset(offset)

    result = await session.scalars(query)
    return list(result.all())


@dataclass(frozen=True)
class AuditChainVerification:
    """Outcome of verifying one organization's audit hash chain."""

    organization_id: uuid.UUID
    ok: bool
    checked: int
    head_hash: str | None
    broken_at: uuid.UUID | None
    reason: str | None


async def verify_audit_chain(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
) -> AuditChainVerification:
    """Verify the tamper-evident hash chain for one organization.

    Events are ordered by ``chain_sequence`` and checked incrementally: the
    sequence must be contiguous from zero, each ``prev_hash`` must equal the
    preceding event's ``hash`` and each ``hash`` must equal
    ``SHA256(prev_hash || canonical_json(entry))`` recomputed from the stored
    row. Any divergence means a row was altered or removed after the fact.

    Rows written before the chain was introduced have a null ``chain_sequence``
    and are ignored; verification covers the chained suffix.
    """

    result = await session.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.organization_id == organization_id,
            AuditEvent.chain_sequence.is_not(None),
        )
        .order_by(AuditEvent.chain_sequence.asc())
    )
    events = list(result.all())

    expected_prev: str | None = None

    for index, event in enumerate(events):
        if event.chain_sequence != index:
            return AuditChainVerification(
                organization_id=organization_id,
                ok=False,
                checked=index,
                head_hash=expected_prev,
                broken_at=event.id,
                reason="sequence_gap",
            )

        if event.prev_hash != expected_prev:
            return AuditChainVerification(
                organization_id=organization_id,
                ok=False,
                checked=index,
                head_hash=expected_prev,
                broken_at=event.id,
                reason="prev_hash_mismatch",
            )

        if _compute_entry_hash(event.prev_hash, event) != event.hash:
            return AuditChainVerification(
                organization_id=organization_id,
                ok=False,
                checked=index,
                head_hash=expected_prev,
                broken_at=event.id,
                reason="hash_mismatch",
            )

        expected_prev = event.hash

    return AuditChainVerification(
        organization_id=organization_id,
        ok=True,
        checked=len(events),
        head_hash=expected_prev,
        broken_at=None,
        reason=None,
    )
