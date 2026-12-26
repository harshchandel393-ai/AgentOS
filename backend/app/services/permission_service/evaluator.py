from datetime import UTC, datetime
from math import isfinite
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.permission_grant import PermissionGrant
from app.models.policy import Policy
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

POLICY_EFFECT_MAP = {
    "require_approval": Effect.REQUIRE_APPROVAL,
    "deny": Effect.DENY,
}

CONDITION_OPERATORS = {"eq", "in", "not_in", "gt"}


def _policy_to_rule(policy: Policy, organization_id: UUID) -> Rule:
    """Convert a persisted policy into a validated permission rule."""

    if policy.effect not in POLICY_EFFECT_MAP:
        raise ValueError("Invalid policy effect.")

    if (
        not isinstance(policy.tool_pattern, str)
        or not policy.tool_pattern.strip()
        or not isinstance(policy.resource_pattern, str)
        or not policy.resource_pattern.strip()
    ):
        raise ValueError("Invalid policy pattern.")

    if (
        isinstance(policy.priority, bool)
        or not isinstance(policy.priority, int)
        or policy.priority < 0
    ):
        raise ValueError("Invalid policy priority.")

    if not isinstance(policy.conditions, list):
        raise TypeError("Invalid policy conditions.")

    conditions = []

    for condition in policy.conditions:
        if not isinstance(condition, dict):
            raise TypeError("Invalid policy condition.")

        field = condition.get("field")
        operator = condition.get("operator")

        if not isinstance(field, str) or not field.strip():
            raise ValueError("Invalid policy condition field.")

        if operator not in CONDITION_OPERATORS:
            raise ValueError("Invalid policy condition operator.")

        if "value" not in condition:
            raise ValueError("Missing policy condition value.")

        value = condition["value"]

        if operator in {"in", "not_in"} and (
            not isinstance(value, list) or not value
        ):
            raise ValueError("Invalid policy list condition.")

        if operator == "gt":
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
            ):
                raise ValueError("Invalid numeric policy condition.")

            if not isfinite(value):
                raise ValueError("Invalid numeric policy condition.")

        conditions.append((field, operator, value))

    return Rule(
        id=str(policy.id),
        org_id=str(organization_id),
        effect=POLICY_EFFECT_MAP[policy.effect],
        tool_pattern=policy.tool_pattern,
        resource_pattern=policy.resource_pattern,
        priority=policy.priority,
        conditions=tuple(conditions),
    )


async def evaluate_agent_permission(
    db: AsyncSession,
    request: Request,
    rules: list[Rule] | None = None,
) -> Decision:
    """Evaluate an agent request using database grants and policies."""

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

    policy_result = await db.scalars(
        select(Policy).where(
            Policy.organization_id == organization_id,
            Policy.is_active.is_(True),
        )
    )

    database_rules: list[Rule] = []

    for policy in policy_result.all():
        try:
            database_rules.append(
                _policy_to_rule(policy, organization_id)
            )
        except (TypeError, ValueError):
            return Decision(Effect.DENY, "invalid_policy_configuration")

    combined_rules = [*(rules or []), *database_rules]

    return evaluate(
        request=request,
        agent_status=agent.status,
        grants=grants,
        rules=combined_rules,
    )
