import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval_request import ApprovalRequest
from app.models.organization_membership import OrganizationMembership
from app.models.tool_execution import ToolExecution
from app.services.approval_service import create_approval_request
from app.services.audit_service import record_audit_event
from app.services.execution_service.fingerprint import (
    fingerprint_arguments,
    fingerprint_execution_request,
    validate_handler_output,
)
from app.services.execution_service.handlers import (
    HandlerRegistration,
)
from app.services.execution_service.permissions import (
    evaluate_execution_permission,
)
from app.services.execution_service.resolver import (
    ToolHandlerNotFoundError,
    resolve_tool_handler,
)
from app.services.execution_service.resources import (
    ExecutionResourceConflictError,
    ExecutionResourceNotFoundError,
    load_execution_resources,
)
from app.services.execution_service.schemas import ToolExecutionRequest
from app.services.permission_engine import Effect

# Audit metadata values must match the audit service allowlist pattern. The
# client-controlled action is only recorded when it is safe to do so.
_AUDIT_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:/@-]+$")

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "blocked"})


class ExecutionGatewayError(Exception):
    """Base exception for execution gateway failures."""


class ExecutionGatewayConflictError(ExecutionGatewayError):
    """Raised when an execution request conflicts with existing state."""


class ExecutionGatewayValidationError(ExecutionGatewayError):
    """Raised when execution arguments or handlers are invalid."""


class ExecutionGatewayNotFoundError(ExecutionGatewayError):
    """Raised when an execution or its approval cannot be found."""


class ExecutionGatewayForbiddenError(ExecutionGatewayError):
    """Raised when the actor may not resume an execution."""


async def _find_existing_execution(
    db: AsyncSession,
    *,
    organization_id: UUID,
    idempotency_key: str,
) -> ToolExecution | None:
    return await db.scalar(
        select(ToolExecution).where(
            ToolExecution.organization_id == organization_id,
            ToolExecution.idempotency_key == idempotency_key,
        )
    )


async def _load_execution(
    db: AsyncSession,
    *,
    organization_id: UUID,
    execution_id: UUID,
) -> ToolExecution | None:
    """Load an execution, refreshing any stale identity-mapped instance."""

    return await db.scalar(
        select(ToolExecution)
        .where(
            ToolExecution.id == execution_id,
            ToolExecution.organization_id == organization_id,
        )
        .execution_options(populate_existing=True)
    )


async def get_execution(
    db: AsyncSession,
    *,
    organization_id: UUID,
    execution_id: UUID,
) -> ToolExecution | None:
    """Return a single organization-scoped execution, if it exists."""

    return await _load_execution(
        db,
        organization_id=organization_id,
        execution_id=execution_id,
    )


def _validate_arguments(
    registration: HandlerRegistration,
    arguments: dict,
) -> dict:
    try:
        validated = registration.argument_model.model_validate(arguments)
        result = validated.model_dump(mode="python")
        fingerprint_arguments(result)
        return result
    except Exception as exc:
        raise ExecutionGatewayValidationError(
            "Execution arguments failed validation."
        ) from exc


async def _record_execution_audit(
    db: AsyncSession,
    *,
    organization_id: UUID,
    actor_id: UUID,
    execution: ToolExecution,
    event_type: str,
    outcome: str,
    reason_code: str,
) -> None:
    metadata: dict[str, object] = {
        "status": execution.status,
        "permission_decision": execution.permission_decision,
        "reason_code": reason_code,
    }

    if _AUDIT_SAFE_VALUE.fullmatch(execution.action):
        metadata["action"] = execution.action

    await record_audit_event(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        event_type=event_type,
        target_type="tool_execution",
        target_id=str(execution.id),
        outcome=outcome,
        metadata=metadata,
    )


async def claim_execution(
    db: AsyncSession,
    *,
    organization_id: UUID,
    execution_id: UUID,
    from_status: str = "pending",
) -> bool:
    """Atomically transition an execution to ``running``.

    Uses a single conditional UPDATE so that exactly one worker can claim a
    given execution. The transition is committed before the caller performs
    any external work. Returns ``True`` only when this caller performed the
    transition, and ``False`` when another worker already owns or finished
    the execution (which must never be retried).
    """

    result = await db.execute(
        update(ToolExecution)
        .where(
            ToolExecution.id == execution_id,
            ToolExecution.organization_id == organization_id,
            ToolExecution.status == from_status,
        )
        .values(status="running", started_at=datetime.now(UTC))
    )

    await db.commit()

    return result.rowcount == 1


async def _finalize_execution(
    db: AsyncSession,
    *,
    organization_id: UUID,
    actor_id: UUID,
    execution_id: UUID,
    status_value: str,
    event_type: str,
    outcome: str,
    reason_code: str,
    error_code: str | None = None,
    error_message: str | None = None,
    result_metadata: dict | None = None,
) -> ToolExecution:
    execution = await _load_execution(
        db,
        organization_id=organization_id,
        execution_id=execution_id,
    )

    if execution is None:
        raise ExecutionGatewayError(
            "Execution record could not be recovered."
        )

    execution.status = status_value
    execution.error_code = error_code
    execution.error_message = error_message

    if result_metadata is not None:
        execution.result_metadata = result_metadata

    if status_value in _TERMINAL_STATUSES:
        execution.completed_at = datetime.now(UTC)

    await _record_execution_audit(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        execution=execution,
        event_type=event_type,
        outcome=outcome,
        reason_code=reason_code,
    )

    await db.commit()
    return execution


async def _claim_and_run(
    db: AsyncSession,
    *,
    organization_id: UUID,
    actor_id: UUID,
    execution_id: UUID,
    from_status: str,
    registration: HandlerRegistration,
    arguments: dict,
    approval_id: UUID | None = None,
) -> ToolExecution:
    claimed = await claim_execution(
        db,
        organization_id=organization_id,
        execution_id=execution_id,
        from_status=from_status,
    )

    if not claimed:
        # Another worker owns or already finished this execution. Never
        # invoke the handler and never retry a running execution.
        await db.rollback()
        current = await _load_execution(
            db,
            organization_id=organization_id,
            execution_id=execution_id,
        )
        if current is None:
            raise ExecutionGatewayError(
                "Execution record could not be recovered."
            )
        return current

    execution = await _load_execution(
        db,
        organization_id=organization_id,
        execution_id=execution_id,
    )
    if execution is None:
        raise ExecutionGatewayError(
            "Execution record could not be recovered."
        )

    if approval_id is not None:
        await _record_execution_audit(
            db,
            organization_id=organization_id,
            actor_id=actor_id,
            execution=execution,
            event_type="tool_execution.approval_continued",
            outcome="pending",
            reason_code="approval_continued",
        )

    await _record_execution_audit(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        execution=execution,
        event_type="tool_execution.started",
        outcome="pending",
        reason_code="execution_started",
    )

    await db.commit()

    try:
        # The trusted handler runs outside of any database transaction.
        result = await registration.handler(arguments)
        result_metadata = validate_handler_output(result)
    except Exception:  # noqa: BLE001
        await db.rollback()
        return await _finalize_execution(
            db,
            organization_id=organization_id,
            actor_id=actor_id,
            execution_id=execution_id,
            status_value="failed",
            event_type="tool_execution.failed",
            outcome="failure",
            reason_code="handler_execution_failed",
            error_code="handler_execution_failed",
            error_message="The trusted tool handler failed.",
        )

    return await _finalize_execution(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        execution_id=execution_id,
        status_value="succeeded",
        event_type="tool_execution.succeeded",
        outcome="success",
        reason_code="execution_succeeded",
        result_metadata=result_metadata,
    )


async def execute_tool_request(
    db: AsyncSession,
    *,
    organization_id: UUID,
    requested_by: UUID,
    payload: ToolExecutionRequest,
) -> ToolExecution:
    """
    Validate, authorize, and route a tool execution request.

    The caller must authenticate the user and verify active organization
    membership before calling this service.
    """
    if not isinstance(payload, ToolExecutionRequest):
        raise TypeError("payload must be a ToolExecutionRequest.")

    try:
        agent, tool = await load_execution_resources(
            db,
            organization_id=organization_id,
            agent_id=payload.agent_id,
            tool_id=payload.tool_id,
        )
    except (
        ExecutionResourceNotFoundError,
        ExecutionResourceConflictError,
    ):
        await db.rollback()
        raise

    # Validate generic JSON safety before authorization, without resolving
    # or invoking any tool-specific handler.
    fingerprint_arguments(payload.arguments)

    input_hash = fingerprint_execution_request(
        organization_id=organization_id,
        agent_id=agent.id,
        tool_id=tool.id,
        action=payload.action,
        resource=payload.resource,
        arguments=payload.arguments,
    )

    if payload.idempotency_key is not None:
        existing = await _find_existing_execution(
            db,
            organization_id=organization_id,
            idempotency_key=payload.idempotency_key,
        )

        if existing is not None:
            # Existing executions in any state are returned as-is and are
            # never re-executed. The object is returned without rolling the
            # session back so that it is not expired for the caller.
            if existing.input_hash != input_hash:
                await db.rollback()
                raise ExecutionGatewayConflictError(
                    "Idempotency key was already used for a different request."
                )

            return existing

    decision = await evaluate_execution_permission(
        db,
        organization_id=organization_id,
        agent_id=agent.id,
        tool=tool,
        action=payload.action,
        resource=payload.resource,
    )

    decision_map = {
        Effect.ALLOW: "allow",
        Effect.REQUIRE_APPROVAL: "require_approval",
        Effect.DENY: "deny",
    }

    permission_decision = decision_map.get(decision.effect)

    if permission_decision is None:
        await db.rollback()
        raise ExecutionGatewayError(
            "Permission evaluator returned an invalid decision."
        )

    registration = None
    arguments = None

    # Handlers are only resolved for ALLOW decisions. DENY and
    # REQUIRE_APPROVAL must never touch the handler registry.
    if decision.effect == Effect.ALLOW:
        try:
            registration = resolve_tool_handler(tool)
        except ToolHandlerNotFoundError as exc:
            await db.rollback()
            raise ExecutionGatewayValidationError(
                "No trusted handler is available for this tool."
            ) from exc

        arguments = _validate_arguments(
            registration,
            payload.arguments,
        )

    now = datetime.now(UTC)

    if decision.effect == Effect.DENY:
        status = "blocked"
    elif decision.effect == Effect.REQUIRE_APPROVAL:
        status = "awaiting_approval"
    else:
        status = "pending"

    execution = ToolExecution(
        organization_id=organization_id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=requested_by,
        action=payload.action,
        resource=payload.resource,
        permission_decision=permission_decision,
        permission_reason=str(decision.reason)[:150],
        status=status,
        idempotency_key=payload.idempotency_key,
        input_hash=input_hash,
        completed_at=now if status == "blocked" else None,
    )

    db.add(execution)

    try:
        await db.flush()

        await _record_execution_audit(
            db,
            organization_id=organization_id,
            actor_id=requested_by,
            execution=execution,
            event_type="tool_execution.requested",
            outcome="pending",
            reason_code="execution_requested",
        )

        if decision.effect == Effect.DENY:
            await _record_execution_audit(
                db,
                organization_id=organization_id,
                actor_id=requested_by,
                execution=execution,
                event_type="tool_execution.blocked",
                outcome="denied",
                reason_code="permission_denied",
            )

        elif decision.effect == Effect.REQUIRE_APPROVAL:
            await create_approval_request(
                db,
                organization_id=organization_id,
                execution_id=execution.id,
                requested_by=requested_by,
            )

            await _record_execution_audit(
                db,
                organization_id=organization_id,
                actor_id=requested_by,
                execution=execution,
                event_type="tool_execution.awaiting_approval",
                outcome="pending",
                reason_code="approval_required",
            )

        await db.commit()

    except IntegrityError as exc:
        await db.rollback()

        if payload.idempotency_key is not None:
            existing = await _find_existing_execution(
                db,
                organization_id=organization_id,
                idempotency_key=payload.idempotency_key,
            )

            if existing is not None:
                # The freshly loaded row is returned without another
                # rollback so the caller receives a non-expired instance.
                if existing.input_hash != input_hash:
                    raise ExecutionGatewayConflictError(
                        "Idempotency key was already used for a different request."
                    ) from exc

                return existing

        raise ExecutionGatewayConflictError(
            "Execution request conflicts with existing database state."
        ) from exc

    except Exception:
        await db.rollback()
        raise

    if decision.effect != Effect.ALLOW:
        return execution

    return await _claim_and_run(
        db,
        organization_id=organization_id,
        actor_id=requested_by,
        execution_id=execution.id,
        from_status="pending",
        registration=registration,
        arguments=arguments,
    )


async def continue_approved_execution(
    db: AsyncSession,
    *,
    organization_id: UUID,
    execution_id: UUID,
    actor_id: UUID,
    arguments: dict,
) -> ToolExecution:
    """Resume an execution whose approval request has been granted.

    Lock ordering is enforced as membership -> approval -> execution, matching
    the approval review service. The request fingerprint must match the stored
    (immutable) hash and permissions are re-evaluated before execution.
    """

    if not isinstance(arguments, dict):
        raise TypeError("arguments must be a dictionary.")

    membership = await db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == actor_id,
            OrganizationMembership.is_active.is_(True),
        )
        .with_for_update()
    )

    if membership is None:
        await db.rollback()
        raise ExecutionGatewayForbiddenError(
            "An active organization membership is required."
        )

    approval = await db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.organization_id == organization_id,
            ApprovalRequest.execution_id == execution_id,
        )
        .with_for_update()
    )

    if approval is None:
        await db.rollback()
        raise ExecutionGatewayNotFoundError(
            "Approval request not found."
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
        await db.rollback()
        raise ExecutionGatewayNotFoundError("Execution not found.")

    if approval.status != "approved":
        await db.rollback()
        raise ExecutionGatewayConflictError(
            "Approval has not been granted."
        )

    if approval.expires_at <= datetime.now(UTC):
        # Keep the approval state consistent with the blocked execution.
        approval.status = "expired"
        return await _finalize_execution(
            db,
            organization_id=organization_id,
            actor_id=actor_id,
            execution_id=execution_id,
            status_value="blocked",
            event_type="tool_execution.blocked",
            outcome="denied",
            reason_code="approval_expired",
            error_code="approval_expired",
            error_message="Approval request expired.",
        )

    if (
        execution.status != "awaiting_approval"
        or execution.permission_decision != "require_approval"
    ):
        await db.rollback()
        raise ExecutionGatewayConflictError(
            "Execution is no longer awaiting approval."
        )

    # Preserve the immutable request fingerprint.
    input_hash = fingerprint_execution_request(
        organization_id=organization_id,
        agent_id=execution.agent_id,
        tool_id=execution.tool_id,
        action=execution.action,
        resource=execution.resource,
        arguments=arguments,
    )

    if input_hash != execution.input_hash:
        await db.rollback()
        raise ExecutionGatewayConflictError(
            "Arguments do not match the original execution request."
        )

    try:
        _agent, tool = await load_execution_resources(
            db,
            organization_id=organization_id,
            agent_id=execution.agent_id,
            tool_id=execution.tool_id,
        )
    except (
        ExecutionResourceNotFoundError,
        ExecutionResourceConflictError,
    ):
        return await _finalize_execution(
            db,
            organization_id=organization_id,
            actor_id=actor_id,
            execution_id=execution_id,
            status_value="blocked",
            event_type="tool_execution.blocked",
            outcome="denied",
            reason_code="execution_resources_invalid",
            error_code="execution_resources_invalid",
            error_message="Execution resources are no longer available.",
        )

    decision = await evaluate_execution_permission(
        db,
        organization_id=organization_id,
        agent_id=execution.agent_id,
        tool=tool,
        action=execution.action,
        resource=execution.resource,
    )

    if decision.effect == Effect.DENY:
        return await _finalize_execution(
            db,
            organization_id=organization_id,
            actor_id=actor_id,
            execution_id=execution_id,
            status_value="blocked",
            event_type="tool_execution.blocked",
            outcome="denied",
            reason_code="permission_denied",
            error_code="permission_denied",
            error_message="Permission was denied on re-evaluation.",
        )

    # An approved execution proceeds when re-evaluation yields ALLOW or still
    # REQUIRE_APPROVAL (the approval has already been granted). Only a DENY
    # at re-evaluation, handled above, stops execution.

    try:
        registration = resolve_tool_handler(tool)
        validated_arguments = _validate_arguments(registration, arguments)
    except (ToolHandlerNotFoundError, ExecutionGatewayValidationError):
        return await _finalize_execution(
            db,
            organization_id=organization_id,
            actor_id=actor_id,
            execution_id=execution_id,
            status_value="failed",
            event_type="tool_execution.failed",
            outcome="failure",
            reason_code="handler_not_available",
            error_code="handler_not_available",
            error_message="No trusted handler is available for this tool.",
        )

    return await _claim_and_run(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        execution_id=execution_id,
        from_status="awaiting_approval",
        registration=registration,
        arguments=validated_arguments,
        approval_id=approval.id,
    )
