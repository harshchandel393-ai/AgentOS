from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool import Tool
from app.services.permission_engine import (
    Decision,
    Effect,
    Request,
)
from app.services.permission_service.evaluator import (
    evaluate_agent_permission,
)
from app.services.tool_registry import APPROVAL_RISK_LEVELS


async def evaluate_execution_permission(
    db: AsyncSession,
    *,
    organization_id: UUID,
    agent_id: UUID,
    tool: Tool,
    action: str,
    resource: str,
) -> Decision:
    if not isinstance(tool, Tool):
        return Decision(Effect.DENY, "invalid_tool_identity")

    if (
        tool.organization_id != organization_id
        or tool.status != "active"
    ):
        return Decision(Effect.DENY, "invalid_tool_identity")

    resolved_tool_id = await db.scalar(
        select(Tool.id).where(
            Tool.organization_id == organization_id,
            Tool.name == tool.name,
        )
    )

    if resolved_tool_id != tool.id:
        return Decision(Effect.DENY, "tool_identity_mismatch")

    request = Request(
        org_id=str(organization_id),
        agent_id=str(agent_id),
        tool=tool.name,
        action=action,
        resource=resource,
    )

    decision = await evaluate_agent_permission(db, request)

    # Blueprint §8.2: a tool's risk classification is respected by the
    # authorization/approval gateway. A high- or critical-risk tool escalates
    # an otherwise-allowed execution into one that needs human approval. The
    # escalation only ever tightens the decision -- a DENY is never relaxed.
    if (
        decision.effect == Effect.ALLOW
        and getattr(tool, "risk", None) in APPROVAL_RISK_LEVELS
    ):
        return Decision(
            Effect.REQUIRE_APPROVAL,
            "tool_risk_requires_approval",
        )

    return decision
