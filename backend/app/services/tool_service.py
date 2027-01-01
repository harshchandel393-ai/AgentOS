from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool import Tool
from app.schemas.tools import ToolCreate, ToolUpdate
from app.services.tool_registry import (
    ToolRegistryValidationError,
    validate_adapter_action,
)


def _is_enabled(value: bool) -> str:
    return "active" if value else "disabled"


async def create_tool(
    db: AsyncSession,
    organization_id: UUID,
    user_id: UUID,
    tool_data: ToolCreate,
) -> Tool:
    # Blueprint §8.2: the adapter must be registered and expose the declared
    # action. Validated server-side so a direct API call cannot register a
    # tool the gateway could never execute.
    validate_adapter_action(tool_data.adapter_key, tool_data.action)

    tool = Tool(
        organization_id=organization_id,
        created_by=user_id,
        name=tool_data.name.strip(),
        description=tool_data.description,
        tool_type=tool_data.adapter_key,
        action=tool_data.action,
        risk=tool_data.risk,
        input_schema=tool_data.input_schema,
        configuration=tool_data.configuration,
        status=_is_enabled(tool_data.enabled),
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

    adapter_key = update_data.pop("adapter_key", None)
    action = update_data.pop("action", None)
    enabled = update_data.pop("enabled", None)
    status_value = update_data.pop("status", None)

    # Validate the *effective* adapter/action pair: a change to either half
    # must still describe a supported (adapter, action) combination.
    if adapter_key is not None or action is not None:
        validate_adapter_action(
            adapter_key if adapter_key is not None else tool.tool_type,
            action if action is not None else tool.action,
        )

    if adapter_key is not None:
        tool.tool_type = adapter_key

    if action is not None:
        tool.action = action

    # ``enabled`` and ``status`` are two names for the same state.
    if (
        enabled is not None
        and status_value is not None
        and _is_enabled(enabled) != status_value
    ):
        raise ToolRegistryValidationError(
            "'enabled' and 'status' must not disagree."
        )

    if enabled is not None:
        tool.status = _is_enabled(enabled)
    elif status_value is not None:
        tool.status = status_value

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
