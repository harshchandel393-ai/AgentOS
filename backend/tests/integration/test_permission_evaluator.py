import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models.agent import Agent
from app.models.organization import Organization
from app.models.permission_grant import PermissionGrant
from app.models.policy import Policy
from app.models.tool import Tool
from app.models.user import User
from app.services.permission_engine import Effect, Request
from app.services.permission_service.evaluator import (
    _policy_to_rule,
    evaluate_agent_permission,
)


async def create_identity(db_session):
    suffix = uuid.uuid4().hex[:10]

    user = User(
        full_name="Evaluator Tester",
        email=f"evaluator-{suffix}@example.com",
        hashed_password="test-password-hash",
    )
    organization = Organization(
        name="Evaluator Test Organization",
        slug=f"evaluator-test-{suffix}",
    )

    db_session.add_all([user, organization])
    await db_session.flush()

    return user, organization


async def create_agent(db_session, user, organization, status="active"):
    agent = Agent(
        organization_id=organization.id,
        created_by=user.id,
        name=f"Test Agent {uuid.uuid4().hex[:8]}",
        agent_type="research",
        status=status,
    )
    db_session.add(agent)
    await db_session.flush()

    return agent


async def create_tool(db_session, user, organization, status="active"):
    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Web Search",
        tool_type="web_search",
        configuration={},
        status=status,
    )
    db_session.add(tool)
    await db_session.flush()

    return tool


async def create_grant(
    db_session,
    user,
    organization,
    agent,
    effect="allow",
    expires_at=None,
    revoked_at=None,
):
    await create_tool(db_session, user, organization)

    grant = PermissionGrant(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_name="Web Search",
        action="search",
        resource_pattern="public/*",
        effect=effect,
        expires_at=expires_at,
        revoked_at=revoked_at,
        created_by=user.id,
    )
    db_session.add(grant)
    await db_session.flush()

    return grant


async def create_policy(
    db_session,
    user,
    organization,
    name="Test Policy",
    effect="deny",
    is_active=True,
    conditions=None,
):
    policy = Policy(
        organization_id=organization.id,
        created_by=user.id,
        name=name,
        effect=effect,
        tool_pattern="Web Search",
        resource_pattern="public/*",
        priority=50,
        conditions=conditions or [],
        is_active=is_active,
    )
    db_session.add(policy)
    await db_session.flush()

    return policy


def make_request(organization, agent, context=None):
    return Request(
        org_id=str(organization.id),
        agent_id=str(agent.id),
        tool="Web Search",
        action="search",
        resource="public/articles",
        context=context or {},
    )


@pytest.mark.asyncio
async def test_active_grant_allows_request(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.ALLOW
    assert decision.reason == "grant"


@pytest.mark.asyncio
async def test_expired_grant_is_ignored(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)

    await create_grant(
        db_session,
        user,
        organization,
        agent,
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "no_matching_grant"


@pytest.mark.asyncio
async def test_revoked_grant_is_ignored(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)

    await create_grant(
        db_session,
        user,
        organization,
        agent,
        revoked_at=datetime.now(UTC),
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "no_matching_grant"


@pytest.mark.asyncio
async def test_disabled_agent_is_denied(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(
        db_session,
        user,
        organization,
        status="disabled",
    )
    await create_grant(db_session, user, organization, agent)

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "agent_not_active"


@pytest.mark.asyncio
async def test_another_organizations_grant_is_ignored(db_session):
    user_a, organization_a = await create_identity(db_session)
    user_b, organization_b = await create_identity(db_session)

    agent_a = await create_agent(db_session, user_a, organization_a)
    agent_b = await create_agent(db_session, user_b, organization_b)

    await create_tool(db_session, user_a, organization_a)
    await create_grant(
        db_session,
        user_b,
        organization_b,
        agent_b,
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization_a, agent_a),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "no_matching_grant"


@pytest.mark.asyncio
async def test_missing_agent_is_denied(db_session):
    _, organization = await create_identity(db_session)

    request = Request(
        org_id=str(organization.id),
        agent_id=str(uuid.uuid4()),
        tool="Web Search",
        action="search",
        resource="public/articles",
    )

    decision = await evaluate_agent_permission(db_session, request)

    assert decision.effect == Effect.DENY
    assert decision.reason == "agent_not_found"


@pytest.mark.asyncio
async def test_approval_grant_requires_approval(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)

    await create_grant(
        db_session,
        user,
        organization,
        agent,
        effect="require_approval",
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.REQUIRE_APPROVAL
    assert decision.reason == "grant"


@pytest.mark.asyncio
async def test_disabled_tool_is_denied_even_with_active_grant(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    tool = await db_session.scalar(
        select(Tool).where(
            Tool.organization_id == organization.id,
            Tool.name == "Web Search",
        )
    )

    assert tool is not None

    tool.status = "disabled"
    await db_session.flush()

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "tool_not_active"


@pytest.mark.asyncio
async def test_missing_tool_is_denied(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "tool_not_found"


@pytest.mark.asyncio
async def test_active_deny_policy_overrides_allow_grant(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    policy = await create_policy(
        db_session,
        user,
        organization,
        effect="deny",
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "policy_rule"
    assert decision.rule_id == str(policy.id)


@pytest.mark.asyncio
async def test_active_approval_policy_overrides_allow_grant(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    policy = await create_policy(
        db_session,
        user,
        organization,
        effect="require_approval",
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.REQUIRE_APPROVAL
    assert decision.reason == "policy_rule"
    assert decision.rule_id == str(policy.id)


@pytest.mark.asyncio
async def test_inactive_policy_is_ignored(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    await create_policy(
        db_session,
        user,
        organization,
        effect="deny",
        is_active=False,
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization, agent),
    )

    assert decision.effect == Effect.ALLOW
    assert decision.reason == "grant"


@pytest.mark.asyncio
async def test_another_organizations_policy_is_ignored(db_session):
    user_a, organization_a = await create_identity(db_session)
    user_b, organization_b = await create_identity(db_session)

    agent_a = await create_agent(db_session, user_a, organization_a)
    await create_grant(db_session, user_a, organization_a, agent_a)

    await create_policy(
        db_session,
        user_b,
        organization_b,
        effect="deny",
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(organization_a, agent_a),
    )

    assert decision.effect == Effect.ALLOW
    assert decision.reason == "grant"


@pytest.mark.asyncio
async def test_matching_policy_condition_requires_approval(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    policy = await create_policy(
        db_session,
        user,
        organization,
        effect="require_approval",
        conditions=[
            {
                "field": "data_classification",
                "operator": "eq",
                "value": "sensitive",
            }
        ],
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(
            organization,
            agent,
            context={"data_classification": "sensitive"},
        ),
    )

    assert decision.effect == Effect.REQUIRE_APPROVAL
    assert decision.reason == "policy_rule"
    assert decision.rule_id == str(policy.id)


@pytest.mark.asyncio
async def test_non_matching_policy_condition_does_not_apply(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    await create_policy(
        db_session,
        user,
        organization,
        effect="deny",
        conditions=[
            {
                "field": "data_classification",
                "operator": "eq",
                "value": "sensitive",
            }
        ],
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(
            organization,
            agent,
            context={"data_classification": "public"},
        ),
    )

    assert decision.effect == Effect.ALLOW
    assert decision.reason == "grant"


@pytest.mark.asyncio
async def test_invalid_persisted_policy_configuration_fails_closed(db_session):
    user, organization = await create_identity(db_session)
    agent = await create_agent(db_session, user, organization)
    await create_grant(db_session, user, organization, agent)

    await create_policy(
        db_session,
        user,
        organization,
        effect="deny",
        conditions=[
            {
                "field": "amount",
                "operator": "gt",
                "value": "NaN",
            }
        ],
    )

    decision = await evaluate_agent_permission(
        db_session,
        make_request(
            organization,
            agent,
            context={"amount": 100},
        ),
    )

    assert decision.effect == Effect.DENY
    assert decision.reason == "invalid_policy_configuration"


@pytest.mark.parametrize(
    "invalid_value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_policy_to_rule_rejects_non_finite_gt_values(invalid_value):
    organization_id = uuid.uuid4()

    policy = Policy(
        id=uuid.uuid4(),
        organization_id=organization_id,
        name="Invalid Numeric Policy",
        effect="deny",
        tool_pattern="*",
        resource_pattern="*",
        priority=50,
        conditions=[
            {
                "field": "amount",
                "operator": "gt",
                "value": invalid_value,
            }
        ],
    )

    with pytest.raises(ValueError, match="Invalid numeric policy condition"):
        _policy_to_rule(policy, organization_id)
