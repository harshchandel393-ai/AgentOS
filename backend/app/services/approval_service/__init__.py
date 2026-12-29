from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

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


async def review_approval_request(
    db: AsyncSession,
    *,
    organization_id: UUID,
    approval_id: UUID,
    reviewer_id: UUID,
    decision: str,
    comment: str | None = None,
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

    if membership is None or membership.role not in {"owner", "admin"}:
        raise ApprovalForbiddenError(
            "Only active organization owners and admins can review approvals."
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
