from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool import Tool
from app.schemas.tools import ToolCreate, ToolUpdate


async def create_tool(
    db: AsyncSession,
    organization_id: UUID,
    user_id: UUID,
    tool_data: ToolCreate,
) -> Tool:
    tool = Tool(
        organization_id=organization_id,
        created_by=user_id,
        name=tool_data.name.strip(),
        description=tool_data.description,
        tool_type=tool_data.tool_type,
        configuration=tool_data.configuration,
    )

    try:
        db.add(tool)
        await db.commit()
        await db.refresh(tool)
        return tool
    except Exception:
        await db.rollback()
        raise


async def list_tools(
    db: AsyncSession,
    organization_id: UUID,
) -> list[Tool]:
    result = await db.scalars(
        select(Tool)
        .where(Tool.organization_id == organization_id)
        .order_by(Tool.created_at.desc())
    )
    return list(result.all())


async def get_tool(
    db: AsyncSession,
    organization_id: UUID,
    tool_id: UUID,
) -> Tool | None:
    return await db.scalar(
        select(Tool).where(
            Tool.id == tool_id,
            Tool.organization_id == organization_id,
        )
    )


async def update_tool(
    db: AsyncSession,
    tool: Tool,
    tool_data: ToolUpdate,
) -> Tool:
    update_data = tool_data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        if value is not None or field == "description":
            if field == "name":
                value = value.strip()
            setattr(tool, field, value)

    try:
        await db.commit()
        await db.refresh(tool)
        return tool
    except Exception:
        await db.rollback()
        raise
