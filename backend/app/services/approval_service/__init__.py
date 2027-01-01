"""Approval request lifecycle: creation, listing and review.

Separation of duties (Blueprint §6.2)
-------------------------------------
Approval decisions enforce segregation of duties server-side, independent of
any frontend control:

* Only an **active** organization member holding the ``decide_approvals``
  capability (``owner``, ``admin`` or ``approver``) may approve or reject.
  Inactive or removed memberships are rejected (fail closed).
* The reviewer must not be the user who requested the execution, nor the user
  who initiated the underlying tool call. This is enforced regardless of the
  reviewer's role, so an owner or admin cannot self-approve.
* All lookups are organization-scoped, so an approval can never be decided
  across a tenant boundary.

The existing guarantees are preserved: expiry, revocation, single-use
consumption, argument-hash binding and tool-call binding are unchanged.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import Capability, has_capability
from app.models.agent_task import AgentTask
from app.models.agent_task_tool_call import AgentTaskToolCall
from app.models.approval_request import ApprovalRequest
from app.models.organization_membership import OrganizationMembership
from app.models.tool_execution import ToolExecution
from app.services.audit_service import record_audit_event


class ApprovalError(Exception):
    pass


class ApprovalNotFoundError(ApprovalError):
    pass


class ApprovalForbiddenError(ApprovalError):
    pass


class ApprovalConflictError(ApprovalError):
    pass


async def create_approval_request(
    db: AsyncSession,
    *,
    organization_id: UUID,
    execution_id: UUID,
    requested_by: UUID,
    expires_in: timedelta = timedelta(hours=24),
    args_hash: str | None = None,
    tool_call_id: UUID | None = None,
) -> ApprovalRequest:
    if (
        expires_in < timedelta(minutes=1)
        or expires_in > timedelta(days=7)
    ):
        raise ValueError(
            "Approval expiry must be between 1 minute and 7 days."
        )

    execution = await db.scalar(
        select(ToolExecution)
        .where(
            ToolExecution.id == execution_id,
            ToolExecution.organization_id == organization_id,
        )
        .with_for_update()
    )

    if execution is None:
        raise ApprovalNotFoundError("Execution not found.")

    if execution.requested_by != requested_by:
        raise ApprovalForbiddenError(
            "Only the execution requester can create its approval request."
        )

    if (
        execution.permission_decision != "require_approval"
        or execution.status != "awaiting_approval"
    ):
        raise ApprovalConflictError(
            "Execution is not awaiting approval."
        )

    existing = await db.scalar(
        select(ApprovalRequest.id).where(
            ApprovalRequest.execution_id == execution_id
        )
    )

    if existing is not None:
        raise ApprovalConflictError(
            "An approval request already exists for this execution."
        )

    approval = ApprovalRequest(
        organization_id=organization_id,
        execution_id=execution_id,
        tool_call_id=tool_call_id,
        args_hash=args_hash,
        requested_by=requested_by,
        status="pending",
        expires_at=datetime.now(UTC) + expires_in,
    )

    db.add(approval)
    await db.flush()

    await record_audit_event(
        db,
        organization_id=organization_id,
        actor_id=requested_by,
        event_type="approval.requested",
        target_type="approval_request",
        target_id=str(approval.id),
        outcome="pending",
        metadata={"execution_id": str(execution_id)},
    )

    return approval


async def list_approval_requests(
    db: AsyncSession,
    *,
    organization_id: UUID,
    status_filter: str | None = None,
) -> list[ApprovalRequest]:
    query = select(ApprovalRequest).where(
        ApprovalRequest.organization_id == organization_id
    )

    if status_filter is not None:
        query = query.where(
            ApprovalRequest.status == status_filter
        )

    result = await db.scalars(
        query.order_by(ApprovalRequest.created_at.desc())
    )

    return list(result.all())


async def get_approval_request(
    db: AsyncSession,
    *,
    organization_id: UUID,
    approval_id: UUID,
) -> ApprovalRequest | None:
    return await db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.organization_id == organization_id,
        )
    )


async def _load_tool_call_initiator(
    db: AsyncSession,
    *,
    organization_id: UUID,
    tool_call_id: UUID | None,
) -> UUID | None:
    """Return the user who initiated the tool call an approval authorizes.

    The initiating user is ``AgentTask.created_by`` — the person who submitted
    the runtime task that produced the approval-required tool call. Returns
    ``None`` when the approval is not linked to a tool call (for example a
    direct API execution). The lookup is organization-scoped so it can never
    resolve across a tenant boundary.
    """

    if tool_call_id is None:
        return None

    return await db.scalar(
        select(AgentTask.created_by)
        .join(
            AgentTaskToolCall,
            AgentTaskToolCall.task_id == AgentTask.id,
        )
        .where(
            AgentTaskToolCall.id == tool_call_id,
            AgentTaskToolCall.organization_id == organization_id,
            AgentTask.organization_id == organization_id,
        )
    )


async def review_approval_request(
    db: AsyncSession,
    *,
    organization_id: UUID,
    approval_id: UUID,
    reviewer_id: UUID,
    decision: str,
    comment: str | None = None,
    args_hash: str | None = None,
) -> ApprovalRequest:
    if decision not in {"approved", "rejected"}:
        raise ValueError(
            "Decision must be approved or rejected."
        )

    membership = await db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == reviewer_id,
            OrganizationMembership.is_active.is_(True),
        )
        .with_for_update()
    )

    if membership is None or not has_capability(
        membership.role, Capability.DECIDE_APPROVALS
    ):
        raise ApprovalForbiddenError(
            "Your organization role does not permit approval decisions."
        )

    approval = await db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.organization_id == organization_id,
        )
        .with_for_update()
    )

    if approval is None:
        raise ApprovalNotFoundError(
            "Approval request not found."
        )

    if approval.requested_by == reviewer_id:
        raise ApprovalForbiddenError(
            "You cannot review your own approval request."
        )

    # A decision may only be applied to the content that was previewed. When
    # the reviewer echoes the argument fingerprint it must match exactly.
    if (
        args_hash is not None
        and approval.args_hash is not None
        and approval.args_hash != args_hash
    ):
        raise ApprovalConflictError(
            "The approval hash does not match the previewed content."
        )

    execution = await db.scalar(
        select(ToolExecution)
        .where(
            ToolExecution.id == approval.execution_id,
            ToolExecution.organization_id == organization_id,
        )
        .with_for_update()
    )

    if execution is None:
        raise ApprovalConflictError(
            "The associated execution no longer exists."
        )

    # --- Separation of duties (Blueprint §6.2) ---------------------------
    # A reviewer must never decide on their own request. The check is applied
    # independently of the reviewer's role, so an owner or admin holding the
    # DECIDE_APPROVALS capability still cannot approve or reject their own
    # execution. It fails closed: an unidentified requester is treated as a
    # conflict rather than silently allowed.
    if execution.requested_by == reviewer_id:
        raise ApprovalForbiddenError(
            "You cannot review your own approval request."
        )

    # The person who initiated the underlying tool call (the runtime task
    # creator) must not decide on that same tool call either.
    tool_call_initiator = await _load_tool_call_initiator(
        db,
        organization_id=organization_id,
        tool_call_id=approval.tool_call_id,
    )

    if (
        tool_call_initiator is not None
        and tool_call_initiator == reviewer_id
    ):
        raise ApprovalForbiddenError(
            "You cannot review a tool call you initiated."
        )

    if approval.status != "pending":
        raise ApprovalConflictError(
            "This approval request has already been reviewed."
        )

    if (
        execution.permission_decision != "require_approval"
        or execution.status != "awaiting_approval"
    ):
        raise ApprovalConflictError(
            "The associated execution is no longer awaiting approval."
        )

    now = datetime.now(UTC)

    if approval.expires_at <= now:
        approval.status = "expired"
        execution.status = "blocked"
        execution.error_code = "approval_expired"
        execution.error_message = "Approval request expired."
        execution.completed_at = now

        await db.flush()

        await record_audit_event(
            db,
            organization_id=organization_id,
            actor_id=None,
            event_type="approval.expired",
            target_type="approval_request",
            target_id=str(approval.id),
            outcome="failure",
            metadata={"execution_id": str(execution.id)},
        )

        return approval

    approval.status = decision
    approval.reviewed_by = reviewer_id
    approval.reviewed_at = now
    approval.review_comment = comment

    if decision == "rejected":
        execution.status = "blocked"
        execution.error_code = "approval_rejected"
        execution.error_message = "Approval request was rejected."
        execution.completed_at = now

    await db.flush()

    await record_audit_event(
        db,
        organization_id=organization_id,
        actor_id=reviewer_id,
        event_type=f"approval.{decision}",
        target_type="approval_request",
        target_id=str(approval.id),
        outcome="success",
        metadata={"execution_id": str(execution.id)},
    )

    return approval


async def revoke_approval_request(
    db: AsyncSession,
    *,
    organization_id: UUID,
    approval_id: UUID,
    actor_id: UUID,
    comment: str | None = None,
) -> ApprovalRequest:
    """Revoke a pending or approved request before it is consumed.

    Revoking is allowed only while the request is ``pending`` or ``approved``.
    A ``consumed`` approval can never be revoked because the action has
    already started, and rejected/expired/revoked approvals are final.
    """

    membership = await db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == actor_id,
            OrganizationMembership.is_active.is_(True),
        )
        .with_for_update()
    )

    if membership is None or not has_capability(
        membership.role, Capability.DECIDE_APPROVALS
    ):
        raise ApprovalForbiddenError(
            "Your organization role does not permit revoking approvals."
        )

    approval = await db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.organization_id == organization_id,
        )
        .with_for_update()
    )

    if approval is None:
        raise ApprovalNotFoundError(
            "Approval request not found."
        )

    if approval.status == "consumed":
        raise ApprovalConflictError(
            "A consumed approval cannot be revoked because the action has "
            "already started."
        )

    if approval.status not in {"pending", "approved"}:
        raise ApprovalConflictError(
            "Only pending or approved approvals can be revoked."
        )

    execution = await db.scalar(
        select(ToolExecution)
        .where(
            ToolExecution.id == approval.execution_id,
            ToolExecution.organization_id == organization_id,
        )
        .with_for_update()
    )

    now = datetime.now(UTC)

    approval.status = "revoked"
    approval.reviewed_by = actor_id
    approval.reviewed_at = now
    approval.review_comment = comment

    if execution is not None and execution.status == "awaiting_approval":
        execution.status = "blocked"
        execution.error_code = "approval_revoked"
        execution.error_message = "Approval request was revoked."
        execution.completed_at = now

    await db.flush()

    await record_audit_event(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        event_type="approval.revoked",
        target_type="approval_request",
        target_id=str(approval.id),
        outcome="success",
        metadata={"execution_id": str(approval.execution_id)},
    )

    return approval
