from collections.abc import AsyncGenerator
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session

from app.core.config import settings

ASYNC_DATABASE_URL = settings.DATABASE_URL.replace(
    "postgresql+psycopg://",
    "postgresql+asyncpg://",
    1,
)

engine = create_async_engine(
    ASYNC_DATABASE_URL,
    pool_pre_ping=True,
    echo=settings.ENVIRONMENT == "development",
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Session key holding the organization currently binding the connection. The
# value is re-applied as ``app.org_id`` on every transaction so the
# row-level-security policies stay in force across commits.
_ORGANIZATION_INFO_KEY = "organization_id"

_SET_ORG_CONTEXT_SQL = text(
    "SELECT set_config('app.org_id', :org_id, true)"
)


@event.listens_for(Session, "after_begin")
def _on_after_begin(session, transaction, connection) -> None:
    if not settings.RLS_ENABLED:
        return

    organization_id = session.info.get(_ORGANIZATION_INFO_KEY)

    if organization_id is None:
        return

    connection.execute(
        _SET_ORG_CONTEXT_SQL,
        {"org_id": str(organization_id)},
    )


async def set_organization_context(
    session: AsyncSession,
    organization_id: UUID | None,
) -> None:
    """Bind the session to a tenant for PostgreSQL row-level security.

    Records the organization on the session (so it is re-applied to every
    later transaction) and sets ``app.org_id`` for the current transaction.
    This is a no-op unless ``RLS_ENABLED`` is set, which keeps the default
    owner-role development and test workflow unchanged.
    """

    if not settings.RLS_ENABLED:
        return

    session.info[_ORGANIZATION_INFO_KEY] = organization_id

    await session.execute(
        _SET_ORG_CONTEXT_SQL,
        {"org_id": str(organization_id) if organization_id else ""},
    )


async def get_db() -> AsyncGenerator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session


async def close_db() -> None:
    await engine.dispose()
