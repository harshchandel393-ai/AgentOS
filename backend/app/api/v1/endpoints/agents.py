from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_user,
    require_capability,
)
from app.core.rbac import ADMIN_ROLES, Capability
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.schemas.agents import AgentCreate, AgentResponse, AgentUpdate
from app.services.agent_service import (
    create_agent,
    get_agent,
    list_agents,
    update_agent,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/agents",
    tags=["Agent Registry"],
)


@router.post(
    "",
    response_model=AgentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_agent(
    organization_id: UUID,
    agent_data: AgentCreate,
    current_user: User = Depends(get_current_user),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.EDIT_REGISTRY)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await create_agent(
            db=db,
            organization_id=organization_id,
            user_id=current_user.id,
            agent_data=agent_data,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An agent with this name already exists.",
        ) from None


@router.get(
    "",
    response_model=list[AgentResponse],
)
async def get_organization_agents(
    organization_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    return await list_agents(
        db=db,
        organization_id=organization_id,
    )


@router.get(
    "/{agent_id}",
    response_model=AgentResponse,
)
async def get_agent_details(
    organization_id: UUID,
    agent_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    agent = await get_agent(
        db=db,
        organization_id=organization_id,
        agent_id=agent_id,
    )

    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found.",
        )

    return agent


@router.patch(
    "/{agent_id}",
    response_model=AgentResponse,
)
async def modify_agent(
    organization_id: UUID,
    agent_id: UUID,
    agent_data: AgentUpdate,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.EDIT_REGISTRY)
    ),
    db: AsyncSession = Depends(get_db),
):
    # Suspending or reactivating an agent is an administrative action
    # (Blueprint §9: "admin+ for status"); editing other fields only needs the
    # registry capability.
    if agent_data.status is not None and membership.role not in ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Changing an agent's status requires owner or admin access.",
        )

    agent = await get_agent(
        db=db,
        organization_id=organization_id,
        agent_id=agent_id,
    )

    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found.",
        )

    try:
        return await update_agent(
            db=db,
            agent=agent,
            agent_data=agent_data,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An agent with this name already exists.",
        ) from None
