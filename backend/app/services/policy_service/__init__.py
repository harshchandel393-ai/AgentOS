from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.policy import Policy
from app.schemas.policies import PolicyCreate, PolicyUpdate


async def create_policy(
    db: AsyncSession,
    organization_id: UUID,
    user_id: UUID,
    policy_data: PolicyCreate,
) -> Policy:
    policy = Policy(
        organization_id=organization_id,
        created_by=user_id,
        name=policy_data.name.strip(),
        description=policy_data.description,
        effect=policy_data.effect,
        tool_pattern=policy_data.tool_pattern.strip(),
        resource_pattern=policy_data.resource_pattern.strip(),
        priority=policy_data.priority,
        conditions=[
            condition.model_dump()
            for condition in policy_data.conditions
        ],
    )

    try:
        db.add(policy)
        await db.commit()
        await db.refresh(policy)
        return policy
    except Exception:
        await db.rollback()
        raise


async def list_policies(
    db: AsyncSession,
    organization_id: UUID,
    active_only: bool = False,
) -> list[Policy]:
    query = select(Policy).where(
        Policy.organization_id == organization_id
    )

    if active_only:
        query = query.where(Policy.is_active.is_(True))

    result = await db.scalars(
        query.order_by(Policy.priority.asc(), Policy.created_at.desc())
    )

    return list(result.all())


async def get_policy(
    db: AsyncSession,
    organization_id: UUID,
    policy_id: UUID,
) -> Policy | None:
    return await db.scalar(
        select(Policy).where(
            Policy.id == policy_id,
            Policy.organization_id == organization_id,
        )
    )


async def update_policy(
    db: AsyncSession,
    policy: Policy,
    policy_data: PolicyUpdate,
) -> Policy:
    update_data = policy_data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        if field == "conditions" and value is not None:
            value = [
                condition.model_dump()
                if hasattr(condition, "model_dump")
                else condition
                for condition in value
            ]

        if field in {"name", "tool_pattern", "resource_pattern"}:
            value = value.strip()

        setattr(policy, field, value)

    try:
        await db.commit()
        await db.refresh(policy)
        return policy
    except Exception:
        await db.rollback()
        raise
