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

    return await evaluate_agent_permission(db, request)
