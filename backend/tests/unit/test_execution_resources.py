from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.execution_service import resources


class FakeSession:
    def __init__(self, agent=None, tool=None):
        self.items = iter([agent, tool])

    async def scalar(self, query):
        return next(self.items)


@pytest.mark.asyncio
async def test_loads_active_organization_resources():
    agent = SimpleNamespace(status="active")
    tool = SimpleNamespace(status="active")

    db = FakeSession(agent, tool)

    loaded_agent, loaded_tool = await resources.load_execution_resources(
        db,
        organization_id=uuid4(),
        agent_id=uuid4(),
        tool_id=uuid4(),
    )

    assert loaded_agent is agent
    assert loaded_tool is tool


@pytest.mark.asyncio
async def test_rejects_missing_agent():
    db = FakeSession(None, None)

    with pytest.raises(resources.ExecutionResourceNotFoundError):
        await resources.load_execution_resources(
            db,
            organization_id=uuid4(),
            agent_id=uuid4(),
            tool_id=uuid4(),
        )


@pytest.mark.asyncio
async def test_rejects_missing_tool():
    agent = SimpleNamespace(status="active")
    db = FakeSession(agent, None)

    with pytest.raises(resources.ExecutionResourceNotFoundError):
        await resources.load_execution_resources(
            db,
            organization_id=uuid4(),
            agent_id=uuid4(),
            tool_id=uuid4(),
        )


@pytest.mark.asyncio
async def test_rejects_inactive_agent():
    agent = SimpleNamespace(status="disabled")
    tool = SimpleNamespace(status="active")
    db = FakeSession(agent, tool)

    with pytest.raises(resources.ExecutionResourceConflictError):
        await resources.load_execution_resources(
            db,
            organization_id=uuid4(),
            agent_id=uuid4(),
            tool_id=uuid4(),
        )


@pytest.mark.asyncio
async def test_rejects_inactive_tool():
    agent = SimpleNamespace(status="active")
    tool = SimpleNamespace(status="disabled")
    db = FakeSession(agent, tool)

    with pytest.raises(resources.ExecutionResourceConflictError):
        await resources.load_execution_resources(
            db,
            organization_id=uuid4(),
            agent_id=uuid4(),
            tool_id=uuid4(),
        )
