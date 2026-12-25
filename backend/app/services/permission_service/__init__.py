from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.permission_grant import PermissionGrant
from app.models.tool import Tool
from app.schemas.permissions import PermissionGrantCreate


async def create_permission_grant(
    db: AsyncSession,
    organization_id: UUID,
    user_id: UUID,
    grant_data: PermissionGrantCreate,
) -> PermissionGrant:
    agent = await db.scalar(
        select(Agent).where(
            Agent.id == grant_data.agent_id,
            Agent.organization_id == organization_id,
            Agent.status == "active",
        )
    )

    if agent is None:
        raise ValueError("active_agent_not_found")

    tool = await db.scalar(
        select(Tool).where(
            Tool.organization_id == organization_id,
            Tool.name == grant_data.tool_name.strip(),
            Tool.status == "active",
        )
    )

    if tool is None:
        raise ValueError("active_tool_not_found")

    if grant_data.expires_at is not None:
        expires_at = grant_data.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise ValueError("expiry_must_be_in_the_future")

    grant = PermissionGrant(
        organization_id=organization_id,
        agent_id=agent.id,
        tool_name=tool.name,
        action=grant_data.action.strip(),
        resource_pattern=grant_data.resource_pattern.strip(),
        effect=grant_data.effect,
        expires_at=grant_data.expires_at,
        created_by=user_id,
    )

    try:
        db.add(grant)
        await db.commit()
        await db.refresh(grant)
        return grant
    except Exception:
        await db.rollback()
        raise


async def list_permission_grants(
    db: AsyncSession,
    organization_id: UUID,
    agent_id: UUID | None = None,
) -> list[PermissionGrant]:
    query = select(PermissionGrant).where(
        PermissionGrant.organization_id == organization_id
    )

    if agent_id is not None:
        query = query.where(PermissionGrant.agent_id == agent_id)

    result = await db.scalars(
        query.order_by(PermissionGrant.created_at.desc())
    )
    return list(result.all())


async def get_permission_grant(
    db: AsyncSession,
    organization_id: UUID,
    grant_id: UUID,
) -> PermissionGrant | None:
    return await db.scalar(
        select(PermissionGrant).where(
            PermissionGrant.id == grant_id,
            PermissionGrant.organization_id == organization_id,
        )
    )


async def revoke_permission_grant(
    db: AsyncSession,
    grant: PermissionGrant,
) -> PermissionGrant:
    if grant.revoked_at is not None:
        return grant

    grant.revoked_at = datetime.now(UTC)

    try:
        await db.commit()
        await db.refresh(grant)
        return grant
    except Exception:
        await db.rollback()
        raise
