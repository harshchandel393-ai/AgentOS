"""Organization-wide stale execution recovery.

``sweep_stale_executions`` walks every organization and fails executions that
have been stuck in ``running`` beyond the stale timeout. Each transition is a
conditional update (see ``gateway.recover_stale_executions``), so a live
worker that has already finished is never overwritten.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import Organization
from app.services.execution_service.gateway import (
    MAX_RECOVERY_BATCH,
    MIN_RECOVERY_TIMEOUT_SECONDS,
    recover_stale_executions,
)

# Stable identifier for the Postgres advisory lock that serializes the
# recovery sweep across processes/hosts.
RECOVERY_ADVISORY_LOCK_KEY = 918273645


async def list_organization_ids(
    db: AsyncSession,
) -> list[UUID]:
    result = await db.scalars(select(Organization.id))
    return list(result.all())


async def sweep_stale_executions(
    db: AsyncSession,
    *,
    older_than_seconds: int,
    batch: int = 100,
) -> int:
    """Recover stale executions for every organization.

    Returns the total number of recovered executions. ``older_than_seconds``
    and ``batch`` are validated here so a misconfigured scheduler fails fast
    instead of silently doing nothing.
    """

    if not isinstance(older_than_seconds, int):
        raise TypeError("older_than_seconds must be an integer.")

    if older_than_seconds < MIN_RECOVERY_TIMEOUT_SECONDS:
        raise ValueError(
            "Stale timeout must be at least "
            f"{MIN_RECOVERY_TIMEOUT_SECONDS} seconds."
        )

    if not isinstance(batch, int) or not 1 <= batch <= MAX_RECOVERY_BATCH:
        raise ValueError(
            f"Recovery batch size must be between 1 and {MAX_RECOVERY_BATCH}."
        )

    recovered_total = 0

    for organization_id in await list_organization_ids(db):
        recovered = await recover_stale_executions(
            db,
            organization_id=organization_id,
            actor_id=None,
            older_than_seconds=older_than_seconds,
            limit=batch,
        )
        recovered_total += len(recovered)

    return recovered_total
