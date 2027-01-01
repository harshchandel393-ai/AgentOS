from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_user,
    require_capability,
)
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.schemas.tools import ToolCreate, ToolResponse, ToolUpdate
from app.services.tool_registry import ToolRegistryValidationError
from app.services.tool_service import (
    create_tool,
    get_tool,
    list_tools,
    update_tool,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/tools",
    tags=["Tool Registry"],
)


@router.post(
    "",
    response_model=ToolResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_tool(
    organization_id: UUID,
    tool_data: ToolCreate,
    current_user: User = Depends(get_current_user),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.EDIT_REGISTRY)
    ),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await create_tool(
            db=db,
            organization_id=organization_id,
            user_id=current_user.id,
            tool_data=tool_data,
        )
    except ToolRegistryValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tool with this name already exists.",
        ) from None


@router.get(
    "",
    response_model=list[ToolResponse],
)
async def get_organization_tools(
    organization_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    return await list_tools(
        db=db,
        organization_id=organization_id,
    )


@router.get(
    "/{tool_id}",
    response_model=ToolResponse,
)
async def get_tool_details(
    organization_id: UUID,
    tool_id: UUID,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    tool = await get_tool(
        db=db,
        organization_id=organization_id,
        tool_id=tool_id,
    )

    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found.",
        )

    return tool


@router.patch(
    "/{tool_id}",
    response_model=ToolResponse,
)
async def modify_tool(
    organization_id: UUID,
    tool_id: UUID,
    tool_data: ToolUpdate,
    membership: OrganizationMembership = Depends(
        require_capability(Capability.EDIT_REGISTRY)
    ),
    db: AsyncSession = Depends(get_db),
):
    tool = await get_tool(
        db=db,
        organization_id=organization_id,
        tool_id=tool_id,
    )

    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool not found.",
        )

    try:
        return await update_tool(
            db=db,
            tool=tool,
            tool_data=tool_data,
        )
    except ToolRegistryValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A tool with this name already exists.",
        ) from None
