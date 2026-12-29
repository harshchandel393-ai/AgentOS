from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.tool import Tool


class ExecutionResourceError(Exception):
    """Base exception for execution resource validation."""


class ExecutionResourceNotFoundError(ExecutionResourceError):
    """Raised when an agent or tool is outside the organization."""


class ExecutionResourceConflictError(ExecutionResourceError):
    """Raised when an agent or tool cannot be executed."""


async def load_execution_resources(
    db: AsyncSession,
    *,
    organization_id: UUID,
    agent_id: UUID,
    tool_id: UUID,
) -> tuple[Agent, Tool]:
    agent = await db.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.organization_id == organization_id,
        )
    )

    if agent is None:
        raise ExecutionResourceNotFoundError(
            "Agent not found."
        )

    tool = await db.scalar(
        select(Tool).where(
            Tool.id == tool_id,
            Tool.organization_id == organization_id,
        )
    )

    if tool is None:
        raise ExecutionResourceNotFoundError(
            "Tool not found."
        )

    if agent.status != "active":
        raise ExecutionResourceConflictError(
            "Agent is not active."
        )

    if tool.status != "active":
        raise ExecutionResourceConflictError(
            "Tool is not active."
        )

    return agent, tool
