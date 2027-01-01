from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.execution_service.fingerprint import (
    fingerprint_arguments,
)
from app.services.execution_service.permissions import (
    evaluate_execution_permission,
)
from app.services.execution_service.resources import (
    load_execution_resources,
)
from app.services.permission_engine import Effect

_EFFECT_TO_DECISION = {
    Effect.ALLOW: "allow",
    Effect.REQUIRE_APPROVAL: "require_approval",
    Effect.DENY: "deny",
}


@dataclass(frozen=True)
class AuthorizationResult:
    """The outcome of a dry-run authorization evaluation."""

    decision: str
    reason: str
    rule_id: str | None
    agent_id: UUID
    tool_id: UUID
    action: str
    resource: str


async def authorize_tool_request(
    db: AsyncSession,
    *,
    organization_id: UUID,
    agent_id: UUID,
    tool_id: UUID,
    action: str,
    resource: str,
    arguments: dict,
) -> AuthorizationResult:
    """Evaluate a request against current grants and policies without acting.

    This is a pure read-only simulation: it loads and validates the agent and
    tool, checks the JSON safety of the arguments, and runs the same
    permission evaluation used by the execution gateway. It never persists an
    execution, approval, or audit record, resolves a handler, or returns a
    token. The caller must authenticate the user and verify active
    organization membership before calling this service.
    """

    agent, tool = await load_execution_resources(
        db,
        organization_id=organization_id,
        agent_id=agent_id,
        tool_id=tool_id,
    )

    # Validate generic JSON safety without resolving a tool handler.
    fingerprint_arguments(arguments)

    decision = await evaluate_execution_permission(
        db,
        organization_id=organization_id,
        agent_id=agent.id,
        tool=tool,
        action=action,
        resource=resource,
    )

    mapped_decision = _EFFECT_TO_DECISION.get(decision.effect)

    if mapped_decision is None:
        raise ValueError(
            "Permission evaluator returned an invalid decision."
        )

    return AuthorizationResult(
        decision=mapped_decision,
        reason=str(decision.reason),
        rule_id=decision.rule_id,
        agent_id=agent.id,
        tool_id=tool.id,
        action=action,
        resource=resource,
    )
