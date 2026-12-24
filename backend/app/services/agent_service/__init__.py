from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.schemas.agents import AgentCreate, AgentUpdate


async def create_agent(
    db: AsyncSession,
    organization_id: UUID,
    user_id: UUID,
    agent_data: AgentCreate,
) -> Agent:
    agent = Agent(
        organization_id=organization_id,
        created_by=user_id,
        name=agent_data.name.strip(),
        description=agent_data.description,
        agent_type=agent_data.agent_type,
    )

    try:
        db.add(agent)
        await db.commit()
        await db.refresh(agent)
        return agent
    except Exception:
        await db.rollback()
        raise


async def list_agents(
    db: AsyncSession,
    organization_id: UUID,
) -> list[Agent]:
    result = await db.scalars(
        select(Agent)
        .where(Agent.organization_id == organization_id)
        .order_by(Agent.created_at.desc())
    )

    return list(result.all())


async def get_agent(
    db: AsyncSession,
    organization_id: UUID,
    agent_id: UUID,
) -> Agent | None:
    return await db.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.organization_id == organization_id,
        )
    )


async def update_agent(
    db: AsyncSession,
    agent: Agent,
    agent_data: AgentUpdate,
) -> Agent:
    update_data = agent_data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        if value is not None or field == "description":
            setattr(agent, field, value.strip() if field == "name" else value)

    try:
        await db.commit()
        await db.refresh(agent)
        return agent
    except Exception:
        await db.rollback()
        raise
