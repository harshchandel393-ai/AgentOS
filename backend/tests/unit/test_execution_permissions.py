from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.models.tool import Tool
from app.services.execution_service import permissions
from app.services.permission_engine import Decision, Effect


class FakeSession:
    def __init__(self, resolved_tool_id):
        self.resolved_tool_id = resolved_tool_id

    async def scalar(self, query):
        return self.resolved_tool_id


def make_tool(organization_id=None, status="active"):
    return Tool(
        organization_id=organization_id or uuid4(),
        created_by=uuid4(),
        name="test-tool",
        tool_type="custom",
        configuration={},
        status=status,
    )


@pytest.mark.asyncio
async def test_evaluates_permission_for_matching_tool(monkeypatch):
    organization_id = uuid4()
    tool = make_tool(organization_id)
    expected = Decision(Effect.ALLOW, "grant")

    evaluator = AsyncMock(return_value=expected)
    monkeypatch.setattr(
        permissions,
        "evaluate_agent_permission",
        evaluator,
    )

    result = await permissions.evaluate_execution_permission(
        FakeSession(tool.id),
        organization_id=organization_id,
        agent_id=uuid4(),
        tool=tool,
        action="search",
        resource="public-data",
    )

    assert result == expected
    evaluator.assert_awaited_once()


@pytest.mark.asyncio
async def test_rejects_tool_identity_mismatch(monkeypatch):
    organization_id = uuid4()
    tool = make_tool(organization_id)

    evaluator = AsyncMock()
    monkeypatch.setattr(
        permissions,
        "evaluate_agent_permission",
        evaluator,
    )

    result = await permissions.evaluate_execution_permission(
        FakeSession(uuid4()),
        organization_id=organization_id,
        agent_id=uuid4(),
        tool=tool,
        action="search",
        resource="public-data",
    )

    assert result.effect == Effect.DENY
    assert result.reason == "tool_identity_mismatch"
    evaluator.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_inactive_tool(monkeypatch):
    organization_id = uuid4()
    tool = make_tool(organization_id, status="disabled")

    evaluator = AsyncMock()
    monkeypatch.setattr(
        permissions,
        "evaluate_agent_permission",
        evaluator,
    )

    result = await permissions.evaluate_execution_permission(
        FakeSession(tool.id),
        organization_id=organization_id,
        agent_id=uuid4(),
        tool=tool,
        action="search",
        resource="public-data",
    )

    assert result.effect == Effect.DENY
    assert result.reason == "invalid_tool_identity"
    evaluator.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_tool_from_another_organization(monkeypatch):
    organization_id = uuid4()
    tool = make_tool()

    evaluator = AsyncMock()
    monkeypatch.setattr(
        permissions,
        "evaluate_agent_permission",
        evaluator,
    )

    result = await permissions.evaluate_execution_permission(
        FakeSession(tool.id),
        organization_id=organization_id,
        agent_id=uuid4(),
        tool=tool,
        action="search",
        resource="public-data",
    )

    assert result.effect == Effect.DENY
    assert result.reason == "invalid_tool_identity"
    evaluator.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_invalid_tool_object(monkeypatch):
    evaluator = AsyncMock()
    monkeypatch.setattr(
        permissions,
        "evaluate_agent_permission",
        evaluator,
    )

    result = await permissions.evaluate_execution_permission(
        FakeSession(None),
        organization_id=uuid4(),
        agent_id=uuid4(),
        tool={"name": "test-tool"},
        action="search",
        resource="public-data",
    )

    assert result.effect == Effect.DENY
    assert result.reason == "invalid_tool_identity"
    evaluator.assert_not_awaited()
