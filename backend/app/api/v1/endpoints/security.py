from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_organization_admin
from app.core.pagination import (
    MAX_CURSOR_LENGTH,
    InvalidCursorError,
    decode_cursor,
    trim_page,
)
from app.models.organization_membership import OrganizationMembership
from app.schemas.audit import AuditEventResponse, AuditOutcome
from app.services.audit_service import list_security_events

router = APIRouter(
    prefix="/organizations/{organization_id}/security",
    tags=["Security Center"],
)


@router.get(
    "/events",
    response_model=list[AuditEventResponse],
)
async def get_organization_security_events(
    organization_id: UUID,
    response: Response,
    event_type: str | None = Query(default=None, max_length=100),
    outcome: AuditOutcome | None = Query(default=None),
    cursor: str | None = Query(default=None, max_length=MAX_CURSOR_LENGTH),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    membership: OrganizationMembership = Depends(
        get_current_organization_admin
    ),
    db: AsyncSession = Depends(get_db),
):
    """Return security-relevant audit events for owners and admins only.

    This is the read model behind the Security Center. It returns only the
    curated security event types (denials, approval decisions, permission and
    membership changes). Events are ordered by ``created_at`` then ``id``
    (both descending) and paginated with the opaque ``cursor`` echoed back in
    the ``X-Next-Cursor`` header.
    """

    decoded_cursor = None

    if cursor is not None:
        try:
            decoded_cursor = decode_cursor(cursor)
        except InvalidCursorError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The pagination cursor is invalid.",
            ) from exc

    try:
        events = await list_security_events(
            db,
            organization_id=organization_id,
            event_type=event_type,
            outcome=outcome,
            cursor=decoded_cursor,
            limit=limit + 1,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    page, next_cursor = trim_page(events, limit=limit)

    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor

    return page
