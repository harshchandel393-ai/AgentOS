"""Integration tests for the organization-scoped analytics service.

All figures are derived from real persisted rows; nothing is seeded by the
analytics code itself. Cost is only exercised through an explicit price table,
because the shipped table is intentionally empty.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.security import hash_password
from app.models.agent import Agent
from app.models.agent_task import AgentTask
from app.models.approval_request import ApprovalRequest
from app.models.conversation import Conversation
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.analytics_service import (
    AnalyticsRangeError,
    compute_analytics_summary,
    list_agent_metrics,
    rebuild_agent_metrics,
)
from app.services.analytics_service.pricing import (
    ModelPrice,
    PriceTable,
)


async def create_org(db, label="Analytics"):
    organization = Organization(
        name=f"{label} Organization",
        slug=f"{label.lower()}-{uuid.uuid4().hex[:10]}",
    )
    db.add(organization)
    await db.flush()

    user = User(
        full_name="Analytics Tester",
        email=f"analytics-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db.add(user)
    await db.flush()

    db.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="developer",
            is_active=True,
        )
    )
    await db.flush()

    return organization, user


async def create_agent(db, organization, user, name="Agent"):
    agent = Agent(
        organization_id=organization.id,
        name=f"{name} {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        status="active",
        created_by=user.id,
    )
    db.add(agent)
    await db.flush()
    return agent


async def create_tool(db, organization, user, name="Tool"):
    tool = Tool(
        organization_id=organization.id,
        name=f"{name} {uuid.uuid4().hex[:8]}",
        tool_type="calculator",
        configuration={},
        status="active",
        created_by=user.id,
    )
    db.add(tool)
    await db.flush()
    return tool


async def create_conversation(db, organization, agent, user):
    conversation = Conversation(
        organization_id=organization.id,
        agent_id=agent.id,
        created_by=user.id,
        status="active",
    )
    db.add(conversation)
    await db.flush()
    return conversation


async def add_task(
    db,
    organization,
    agent,
    user,
    conversation,
    *,
    status="succeeded",
    input_tokens=None,
    output_tokens=None,
    model=None,
    created_at=None,
):
    task = AgentTask(
        organization_id=organization.id,
        conversation_id=conversation.id,
        agent_id=agent.id,
        created_by=user.id,
        instruction="do something",
        status=status,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        model=model,
    )

    if created_at is not None:
        task.created_at = created_at

    db.add(task)
    await db.flush()
    return task


async def add_execution(
    db,
    organization,
    agent,
    tool,
    user,
    *,
    status="succeeded",
    decision="allow",
    created_at=None,
):
    execution = ToolExecution(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=user.id,
        action="execute",
        resource="*",
        permission_decision=decision,
        permission_reason="test",
        status=status,
        input_hash="a" * 64,
    )

    if created_at is not None:
        execution.created_at = created_at

    db.add(execution)
    await db.flush()
    return execution


async def add_approval(
    db, organization, execution, user, *, status="pending"
):
    approval = ApprovalRequest(
        organization_id=organization.id,
        execution_id=execution.id,
        requested_by=user.id,
        status=status,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    db.add(approval)
    await db.flush()
    return approval


@pytest.mark.asyncio
async def test_empty_organization_returns_empty_summary(db_session):
    organization, _user = await create_org(db_session, "Empty")

    summary = await compute_analytics_summary(
        db_session, organization_id=organization.id
    )

    assert summary.total_executions == 0
    assert summary.succeeded == 0
    assert summary.failed == 0
    assert summary.denied == 0
    assert summary.success_rate is None
    assert summary.failure_rate is None
    assert summary.runs_by_status == {}
    assert summary.tokens.input == 0
    assert summary.tokens.output == 0
    assert summary.tokens.available is False
    assert summary.cost is None
    assert summary.agents == []
    assert summary.tools == []
    assert summary.trends == []


@pytest.mark.asyncio
async def test_aggregation_counts_match_seeded_rows(db_session):
    organization, user = await create_org(db_session, "Aggregate")
    agent = await create_agent(db_session, organization, user)
    tool = await create_tool(db_session, organization, user)
    conversation = await create_conversation(
        db_session, organization, agent, user
    )

    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        input_tokens=100,
        output_tokens=50,
        model="gpt-test",
    )
    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        input_tokens=200,
        output_tokens=25,
        model="gpt-test",
    )
    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="failed",
    )

    await add_execution(db_session, organization, agent, tool, user)
    await add_execution(
        db_session, organization, agent, tool, user, status="failed"
    )
    await add_execution(
        db_session,
        organization,
        agent,
        tool,
        user,
        status="blocked",
        decision="deny",
    )

    summary = await compute_analytics_summary(
        db_session, organization_id=organization.id
    )

    assert summary.total_executions == 3
    assert summary.succeeded == 1
    assert summary.failed == 1
    assert summary.denied == 1
    assert summary.success_rate == pytest.approx(1 / 3)
    assert summary.failure_rate == pytest.approx(1 / 3)

    assert summary.runs_by_status == {"succeeded": 2, "failed": 1}

    assert summary.tokens.input == 300
    assert summary.tokens.output == 75
    assert summary.tokens.available is True

    assert len(summary.agents) == 1
    agent_row = summary.agents[0]
    assert agent_row.agent_id == agent.id
    assert agent_row.agent_name == agent.name
    assert agent_row.runs == 3
    assert agent_row.succeeded == 2
    assert agent_row.failed == 1
    assert agent_row.denials == 1
    assert agent_row.input_tokens == 300
    assert agent_row.output_tokens == 75

    assert len(summary.tools) == 1
    tool_row = summary.tools[0]
    assert tool_row.tool_id == tool.id
    assert tool_row.calls == 3
    assert tool_row.succeeded == 1
    assert tool_row.failed == 1
    assert tool_row.denied == 1


@pytest.mark.asyncio
async def test_tokens_unavailable_without_usage(db_session):
    organization, user = await create_org(db_session, "NoTokens")
    agent = await create_agent(db_session, organization, user)
    conversation = await create_conversation(
        db_session, organization, agent, user
    )

    await add_task(
        db_session, organization, agent, user, conversation, status="succeeded"
    )

    summary = await compute_analytics_summary(
        db_session, organization_id=organization.id
    )

    assert summary.tokens.input == 0
    assert summary.tokens.output == 0
    assert summary.tokens.available is False
    assert summary.cost is None


@pytest.mark.asyncio
async def test_organization_isolation(db_session):
    org_a, user_a = await create_org(db_session, "OrgA")
    agent_a = await create_agent(db_session, org_a, user_a)
    tool_a = await create_tool(db_session, org_a, user_a)
    conversation_a = await create_conversation(
        db_session, org_a, agent_a, user_a
    )
    await add_task(
        db_session, org_a, agent_a, user_a, conversation_a, status="succeeded"
    )
    await add_execution(db_session, org_a, agent_a, tool_a, user_a)

    org_b, _user_b = await create_org(db_session, "OrgB")

    summary_a = await compute_analytics_summary(
        db_session, organization_id=org_a.id
    )
    summary_b = await compute_analytics_summary(
        db_session, organization_id=org_b.id
    )

    assert summary_a.total_executions == 1
    assert summary_a.runs_by_status == {"succeeded": 1}
    assert summary_b.total_executions == 0
    assert summary_b.runs_by_status == {}


@pytest.mark.asyncio
async def test_date_range_filtering_is_inclusive(db_session):
    organization, user = await create_org(db_session, "Range")
    agent = await create_agent(db_session, organization, user)
    tool = await create_tool(db_session, organization, user)
    conversation = await create_conversation(
        db_session, organization, agent, user
    )

    base = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)

    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        created_at=base,
    )
    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        created_at=base - timedelta(days=5),
    )
    await add_execution(
        db_session,
        organization,
        agent,
        tool,
        user,
        created_at=base,
    )
    await add_execution(
        db_session,
        organization,
        agent,
        tool,
        user,
        created_at=base - timedelta(days=5),
    )

    ranged = await compute_analytics_summary(
        db_session,
        organization_id=organization.id,
        from_=date(2026, 3, 10),
        to=date(2026, 3, 10),
    )

    assert ranged.total_executions == 1
    assert ranged.runs_by_status == {"succeeded": 1}

    full = await compute_analytics_summary(
        db_session, organization_id=organization.id
    )
    assert full.total_executions == 2


@pytest.mark.asyncio
async def test_inverted_range_raises(db_session):
    organization, _user = await create_org(db_session, "BadRange")

    with pytest.raises(AnalyticsRangeError):
        await compute_analytics_summary(
            db_session,
            organization_id=organization.id,
            from_=date(2026, 3, 10),
            to=date(2026, 3, 1),
        )


@pytest.mark.asyncio
async def test_cost_uses_explicit_price_table(db_session):
    organization, user = await create_org(db_session, "Cost")
    agent = await create_agent(db_session, organization, user)
    conversation = await create_conversation(
        db_session, organization, agent, user
    )

    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        input_tokens=2_000,
        output_tokens=1_000,
        model="gpt-test",
    )

    table = PriceTable(
        source="test.table",
        version="v1",
        effective_date=date(2027, 1, 1),
        currency="USD",
        prices={
            "gpt-test": ModelPrice(
                model="gpt-test",
                input_per_1k=Decimal("0.01"),
                output_per_1k=Decimal("0.03"),
            )
        },
    )

    summary = await compute_analytics_summary(
        db_session,
        organization_id=organization.id,
        price_table=table,
    )

    assert summary.cost is not None
    assert summary.cost.amount == Decimal("0.050000")
    assert summary.cost.currency == "USD"
    assert summary.cost.source == "test.table"
    assert summary.cost.version == "v1"


@pytest.mark.asyncio
async def test_cost_is_null_without_price(db_session):
    organization, user = await create_org(db_session, "NoPrice")
    agent = await create_agent(db_session, organization, user)
    conversation = await create_conversation(
        db_session, organization, agent, user
    )

    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        input_tokens=1_000,
        output_tokens=1_000,
        model="unpriced-model",
    )

    summary = await compute_analytics_summary(
        db_session, organization_id=organization.id
    )

    assert summary.cost is None


@pytest.mark.asyncio
async def test_approval_outcomes_are_counted(db_session):
    organization, user = await create_org(db_session, "Approvals")
    agent = await create_agent(db_session, organization, user)
    tool = await create_tool(db_session, organization, user)

    execution_pending = await add_execution(
        db_session,
        organization,
        agent,
        tool,
        user,
        status="awaiting_approval",
        decision="require_approval",
    )
    execution_approved = await add_execution(
        db_session, organization, agent, tool, user, status="succeeded"
    )
    await add_approval(db_session, organization, execution_pending, user)
    await add_approval(
        db_session, organization, execution_approved, user, status="approved"
    )

    summary = await compute_analytics_summary(
        db_session, organization_id=organization.id
    )

    assert summary.approvals.total == 2
    assert summary.approvals.pending == 1
    assert summary.approvals.approved == 1


@pytest.mark.asyncio
async def test_rebuild_agent_metrics_is_idempotent(db_session):
    organization, user = await create_org(db_session, "Metrics")
    agent = await create_agent(db_session, organization, user)
    tool = await create_tool(db_session, organization, user)
    conversation = await create_conversation(
        db_session, organization, agent, user
    )

    day = date(2026, 4, 1)
    stamp = datetime(2026, 4, 1, 9, 0, tzinfo=UTC)

    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        input_tokens=100,
        output_tokens=10,
        model="gpt-test",
        created_at=stamp,
    )
    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="failed",
        created_at=stamp,
    )
    await add_execution(
        db_session,
        organization,
        agent,
        tool,
        user,
        status="blocked",
        decision="deny",
        created_at=stamp,
    )

    first = await rebuild_agent_metrics(
        db_session, organization_id=organization.id, day=day
    )
    second = await rebuild_agent_metrics(
        db_session, organization_id=organization.id, day=day
    )

    assert len(first) == 1
    assert len(second) == 1

    metric = second[0]
    assert metric.runs == 2
    assert metric.failures == 1
    assert metric.denials == 1
    assert metric.input_tokens == 100
    assert metric.output_tokens == 10
    # Cost stays null because no price table entry exists for the model.
    assert metric.estimated_cost is None
    assert metric.price_source is None

    listed = await list_agent_metrics(
        db_session, organization_id=organization.id
    )
    assert len(listed) == 1


@pytest.mark.asyncio
async def test_rebuild_agent_metrics_records_cost_when_fully_priced(
    db_session,
):
    organization, user = await create_org(db_session, "MetricsCost")
    agent = await create_agent(db_session, organization, user)
    conversation = await create_conversation(
        db_session, organization, agent, user
    )

    day = date(2026, 4, 2)
    stamp = datetime(2026, 4, 2, 9, 0, tzinfo=UTC)

    await add_task(
        db_session,
        organization,
        agent,
        user,
        conversation,
        status="succeeded",
        input_tokens=2_000,
        output_tokens=1_000,
        model="gpt-test",
        created_at=stamp,
    )

    table = PriceTable(
        source="test.table",
        version="v2",
        effective_date=date(2027, 1, 1),
        currency="USD",
        prices={
            "gpt-test": ModelPrice(
                model="gpt-test",
                input_per_1k=Decimal("0.01"),
                output_per_1k=Decimal("0.03"),
            )
        },
    )

    metrics = await rebuild_agent_metrics(
        db_session,
        organization_id=organization.id,
        day=day,
        price_table=table,
    )

    assert len(metrics) == 1
    assert metrics[0].estimated_cost == Decimal("0.050000")
    assert metrics[0].price_source == "test.table"
    assert metrics[0].price_version == "v2"
    assert metrics[0].currency == "USD"
