
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.services.permission_engine import (
    Decision,
    Effect,
    Grant,
    Request,
    Rule,
    evaluate,
)

EFFECT_MAP = {
    "allow": Effect.ALLOW,
    "require_approval": Effect.REQUIRE_APPROVAL,
    "deny": Effect.DENY,
}


async def evaluate_agent_permission(
    db: AsyncSession,
    request: Request,
    rules: list[Rule] | None = None,
) -> Decision:
    """Evaluate an agent request using current database permissions."""

    try:
        organization_id = UUID(request.org_id)
        agent_id = UUID(request.agent_id)
    except (ValueError, TypeError, AttributeError):
        return Decision(Effect.DENY, "invalid_request_identity")

    agent = await db.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.organization_id == organization_id,
        )
    )

    if agent is None:
        return Decision(Effect.DENY, "agent_not_found")

    if agent.status != "active":
        return Decision(Effect.DENY, "agent_not_active")

    tool = await db.scalar(
        select(Tool).where(
            Tool.organization_id == organization_id,
            Tool.name == request.tool,
        )
    )

    if tool is None:
        return Decision(Effect.DENY, "tool_not_found")

    if tool.status != "active":
        return Decision(Effect.DENY, "tool_not_active")

    now = datetime.now(UTC)

    result = await db.scalars(
        select(PermissionGrant).where(
            PermissionGrant.organization_id == organization_id,
            PermissionGrant.agent_id == agent_id,
            PermissionGrant.revoked_at.is_(None),
            or_(
                PermissionGrant.expires_at.is_(None),
                PermissionGrant.expires_at > now,
            ),
        )
    )

    grants: list[Grant] = []

    for db_grant in result.all():
        effect = EFFECT_MAP.get(db_grant.effect)

        if effect is None:
            return Decision(Effect.DENY, "invalid_grant_effect")

        grants.append(
            Grant(
                org_id=str(db_grant.organization_id),
                agent_id=str(db_grant.agent_id),
                tool=db_grant.tool_name,
                action=db_grant.action,
                resource_pattern=db_grant.resource_pattern,
                effect=effect,
            )
        )

    return evaluate(
        request=request,
        agent_status=agent.status,
        grants=grants,
        rules=rules or [],
    )
