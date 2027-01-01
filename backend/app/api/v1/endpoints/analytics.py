"""Organization-scoped analytics API (Blueprint §9 ``GET /analytics``, §12.2).

Every route is nested under ``/organizations/{organization_id}`` and requires an
active organization membership, so the numbers are always scoped to one
organization. Reading analytics needs only ``VIEW``; rebuilding the
``agent_metrics`` rollup is administrative.

The summary is derived entirely from stored rows. An organization with no data
gets an empty summary; token and cost figures are honestly absent (never zero)
when the underlying usage or price is unknown.
"""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_organization_admin,
    require_capability,
)
from app.core.rbac import Capability
from app.models.organization_membership import OrganizationMembership
from app.schemas.analytics import AgentMetricResponse, AnalyticsSummaryResponse
from app.services.analytics_service import (
    AnalyticsRangeError,
    compute_analytics_summary,
    list_agent_metrics,
    rebuild_agent_metrics,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/analytics",
    tags=["Analytics"],
)


def _validate_date_range(from_: date | None, to: date | None) -> None:
    if from_ is not None and to is not None and from_ > to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The 'from' date must not be after 'to'.",
        )


@router.get(
    "",
    response_model=AnalyticsSummaryResponse,
)
async def get_organization_analytics(
    organization_id: UUID,
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = Query(default=None),
    agent_id: UUID | None = Query(default=None),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Return the organization analytics summary for an optional date range.

    ``from`` and ``to`` are inclusive calendar dates. An inverted range is
    rejected with ``422``. The response always includes the Blueprint's minimum
    contract (``runs_by_status``, ``decisions_by_effect``, ``tokens``) plus the
    agent, tool, approval, trend and cost breakdowns the Analytics page needs.
    """

    _validate_date_range(from_, to)

    try:
        return await compute_analytics_summary(
            db,
            organization_id=organization_id,
            from_=from_,
            to=to,
            agent_id=agent_id,
        )
    except AnalyticsRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get(
    "/agent-metrics",
    response_model=list[AgentMetricResponse],
)
async def get_organization_agent_metrics(
    organization_id: UUID,
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = Query(default=None),
    agent_id: UUID | None = Query(default=None),
    membership: OrganizationMembership = Depends(
        require_capability(Capability.VIEW)
    ),
    db: AsyncSession = Depends(get_db),
):
    """Return the stored ``agent_metrics`` daily rollups for the organization.

    These are the persisted, rebuildable aggregates. The list is empty until a
    rollup has been built for the requested window — the endpoint never
    fabricates rows.
    """

    _validate_date_range(from_, to)

    return await list_agent_metrics(
        db,
        organization_id=organization_id,
        from_=from_,
        to=to,
        agent_id=agent_id,
    )


@router.post(
    "/agent-metrics/rebuild",
    response_model=list[AgentMetricResponse],
)
async def rebuild_organization_agent_metrics(
    organization_id: UUID,
    day: date = Query(...),
    membership: OrganizationMembership = Depends(
        get_current_organization_admin
    ),
    db: AsyncSession = Depends(get_db),
):
    """Recompute one day's ``agent_metrics`` rollup for the organization.

    The rollup uses absolute counters, so running this repeatedly is
    idempotent: rebuilding a day never double-counts. Restricted to
    organization owners and admins.
    """

    return await rebuild_agent_metrics(
        db,
        organization_id=organization_id,
        day=day,
    )
