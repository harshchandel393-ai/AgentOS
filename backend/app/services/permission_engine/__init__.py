from dataclasses import dataclass, field
from enum import IntEnum
from fnmatch import fnmatchcase
from typing import Any


class Effect(IntEnum):
    """Higher values represent more restrictive decisions."""

    ALLOW = 0
    REQUIRE_APPROVAL = 1
    DENY = 2


@dataclass(frozen=True)
class Request:
    """An agent's request to access a tool and resource."""

    org_id: str
    agent_id: str
    tool: str
    action: str
    resource: str
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Grant:
    """A permission granted to an agent."""

    org_id: str
    agent_id: str
    tool: str
    action: str
    resource_pattern: str
    effect: Effect


@dataclass(frozen=True)
class Rule:
    """An organization-level policy rule."""

    id: str
    org_id: str
    effect: Effect
    tool_pattern: str = "*"
    resource_pattern: str = "*"
    priority: int = 100
    conditions: tuple[tuple[str, str, Any], ...] = ()


@dataclass(frozen=True)
class Decision:
    """The final permission decision."""

    effect: Effect
    reason: str
    rule_id: str | None = None


OPERATORS = {
    "eq": lambda actual, expected: actual == expected,
    "in": lambda actual, expected: actual in expected,
    "not_in": lambda actual, expected: actual not in expected,
    "gt": lambda actual, expected: actual > expected,
}


def _conditions_match(rule: Rule, context: dict[str, Any]) -> bool:
    """Evaluate conditions, applying a rule when a condition fails closed."""

    for name, operator, expected in rule.conditions:
        try:
            if not OPERATORS[operator](context[name], expected):
                return False
        except (KeyError, TypeError):
            # Missing context or unevaluable conditions fail closed.
            continue

    return True


def evaluate(
    request: Request,
    agent_status: str,
    grants: list[Grant],
    rules: list[Rule],
) -> Decision:
    """Evaluate an agent request using grants and restrictive policies.

    This function is deliberately pure: it performs no database,
    network, filesystem, or LLM operations.
    """

    if agent_status != "active":
        return Decision(Effect.DENY, "agent_not_active")

    matching_grants = [
        grant
        for grant in grants
        if (
            grant.org_id,
            grant.agent_id,
            grant.tool,
            grant.action,
        )
        == (
            request.org_id,
            request.agent_id,
            request.tool,
            request.action,
        )
        and fnmatchcase(request.resource, grant.resource_pattern)
    ]

    if not matching_grants:
        return Decision(Effect.DENY, "no_matching_grant")

    best_decision = Decision(
        max(grant.effect for grant in matching_grants),
        "grant",
    )

    applicable_rules = sorted(
        (
            rule
            for rule in rules
            if rule.org_id == request.org_id
            and fnmatchcase(request.tool, rule.tool_pattern)
            and fnmatchcase(request.resource, rule.resource_pattern)
            and _conditions_match(rule, request.context)
        ),
        key=lambda rule: (rule.priority, rule.id),
    )

    for rule in applicable_rules:
        # Policies can restrict permissions, never make them more permissive.
        if rule.effect > best_decision.effect:
            best_decision = Decision(
                rule.effect,
                "policy_rule",
                rule.id,
            )

    return best_decision
