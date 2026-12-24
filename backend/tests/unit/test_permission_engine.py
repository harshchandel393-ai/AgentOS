import pytest

from app.services.permission_engine import (
    Decision,
    Effect,
    Grant,
    Request,
    Rule,
    evaluate,
)


@pytest.fixture
def request_data():
    return Request(
        org_id="org-1",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource="mail:outbound/example.com",
        context={"risk_score": 80},
    )


@pytest.fixture
def allow_grant():
    return Grant(
        org_id="org-1",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource_pattern="mail:outbound/*",
        effect=Effect.ALLOW,
    )


def test_active_agent_with_matching_grant_is_allowed(
    request_data, allow_grant
):
    decision = evaluate(request_data, "active", [allow_grant], [])

    assert decision == Decision(Effect.ALLOW, "grant")


def test_inactive_agent_is_denied(request_data, allow_grant):
    decision = evaluate(request_data, "disabled", [allow_grant], [])

    assert decision.effect == Effect.DENY
    assert decision.reason == "agent_not_active"


def test_missing_grant_is_denied(request_data):
    decision = evaluate(request_data, "active", [], [])

    assert decision.effect == Effect.DENY
    assert decision.reason == "no_matching_grant"


def test_grant_for_another_organization_is_ignored(request_data):
    grant = Grant(
        org_id="org-2",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource_pattern="*",
        effect=Effect.ALLOW,
    )

    decision = evaluate(request_data, "active", [grant], [])

    assert decision.effect == Effect.DENY


def test_grant_for_another_agent_is_ignored(request_data):
    grant = Grant(
        org_id="org-1",
        agent_id="agent-2",
        tool="email.send",
        action="write",
        resource_pattern="*",
        effect=Effect.ALLOW,
    )

    decision = evaluate(request_data, "active", [grant], [])

    assert decision.effect == Effect.DENY


def test_resource_pattern_must_match(request_data):
    grant = Grant(
        org_id="org-1",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource_pattern="mail:outbound/trusted.com",
        effect=Effect.ALLOW,
    )

    decision = evaluate(request_data, "active", [grant], [])

    assert decision.effect == Effect.DENY


def test_matching_approval_grant_requires_approval(
    request_data, allow_grant
):
    approval_grant = Grant(
        org_id="org-1",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource_pattern="mail:outbound/*",
        effect=Effect.REQUIRE_APPROVAL,
    )

    decision = evaluate(
        request_data,
        "active",
        [allow_grant, approval_grant],
        [],
    )

    assert decision.effect == Effect.REQUIRE_APPROVAL


def test_deny_grant_takes_precedence_over_allow(
    request_data, allow_grant
):
    deny_grant = Grant(
        org_id="org-1",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource_pattern="mail:outbound/*",
        effect=Effect.DENY,
    )

    decision = evaluate(
        request_data,
        "active",
        [allow_grant, deny_grant],
        [],
    )

    assert decision.effect == Effect.DENY


def test_policy_can_require_approval(
    request_data, allow_grant
):
    rule = Rule(
        id="rule-1",
        org_id="org-1",
        effect=Effect.REQUIRE_APPROVAL,
        tool_pattern="email.*",
    )

    decision = evaluate(request_data, "active", [allow_grant], [rule])

    assert decision.effect == Effect.REQUIRE_APPROVAL
    assert decision.reason == "policy_rule"
    assert decision.rule_id == "rule-1"


def test_policy_can_deny_allowed_request(
    request_data, allow_grant
):
    rule = Rule(
        id="rule-2",
        org_id="org-1",
        effect=Effect.DENY,
        tool_pattern="email.*",
    )

    decision = evaluate(request_data, "active", [allow_grant], [rule])

    assert decision.effect == Effect.DENY
    assert decision.rule_id == "rule-2"


def test_policy_cannot_make_permission_more_permissive(
    request_data,
):
    approval_grant = Grant(
        org_id="org-1",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource_pattern="*",
        effect=Effect.REQUIRE_APPROVAL,
    )
    allow_rule = Rule(
        id="rule-allow",
        org_id="org-1",
        effect=Effect.ALLOW,
    )

    decision = evaluate(
        request_data,
        "active",
        [approval_grant],
        [allow_rule],
    )

    assert decision.effect == Effect.REQUIRE_APPROVAL
    assert decision.reason == "grant"


def test_policy_for_another_organization_is_ignored(
    request_data, allow_grant
):
    rule = Rule(
        id="other-org-rule",
        org_id="org-2",
        effect=Effect.DENY,
    )

    decision = evaluate(request_data, "active", [allow_grant], [rule])

    assert decision.effect == Effect.ALLOW


def test_matching_condition_applies_policy(
    request_data, allow_grant
):
    rule = Rule(
        id="high-risk",
        org_id="org-1",
        effect=Effect.REQUIRE_APPROVAL,
        conditions=(("risk_score", "gt", 50),),
    )

    decision = evaluate(request_data, "active", [allow_grant], [rule])

    assert decision.effect == Effect.REQUIRE_APPROVAL


def test_non_matching_condition_does_not_apply_policy(
    request_data, allow_grant
):
    rule = Rule(
        id="low-risk",
        org_id="org-1",
        effect=Effect.DENY,
        conditions=(("risk_score", "gt", 90),),
    )

    decision = evaluate(request_data, "active", [allow_grant], [rule])

    assert decision.effect == Effect.ALLOW


def test_missing_condition_field_fails_closed(
    allow_grant,
):
    request = Request(
        org_id="org-1",
        agent_id="agent-1",
        tool="email.send",
        action="write",
        resource="mail:outbound/example.com",
        context={},
    )
    rule = Rule(
        id="missing-context",
        org_id="org-1",
        effect=Effect.DENY,
        conditions=(("risk_score", "gt", 50),),
    )

    decision = evaluate(request, "active", [allow_grant], [rule])

    assert decision.effect == Effect.DENY
    assert decision.rule_id == "missing-context"


def test_rules_are_evaluated_by_priority(
    request_data, allow_grant
):
    approval_rule = Rule(
        id="approval",
        org_id="org-1",
        effect=Effect.REQUIRE_APPROVAL,
        priority=10,
    )
    deny_rule = Rule(
        id="deny",
        org_id="org-1",
        effect=Effect.DENY,
        priority=20,
    )

    decision = evaluate(
        request_data,
        "active",
        [allow_grant],
        [deny_rule, approval_rule],
    )

    assert decision.effect == Effect.DENY
    assert decision.rule_id == "deny"


def test_unknown_condition_operator_fails_closed(
    request_data, allow_grant
):
    rule = Rule(
        id="unknown-operator",
        org_id="org-1",
        effect=Effect.DENY,
        conditions=(("risk_score", "unknown", 50),),
    )

    decision = evaluate(request_data, "active", [allow_grant], [rule])

    assert decision.effect == Effect.DENY
    assert decision.rule_id == "unknown-operator"
