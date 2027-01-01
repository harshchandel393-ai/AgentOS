import os
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.database import get_db
from app.core.rate_limit import reset_rate_limit_state
from app.main import app


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    """Keep the in-memory rate limiter isolated per test."""

    reset_rate_limit_state()
    try:
        yield
    finally:
        reset_rate_limit_state()


@pytest_asyncio.fixture
async def test_engine():
    database_url = os.environ.get("AGENTOS_DATABASE_URL")

    if not database_url:
        raise RuntimeError(
            "AGENTOS_DATABASE_URL must point to agentos_test_db."
        )

    parsed_url = make_url(database_url)

    if parsed_url.database != "agentos_test_db":
        raise RuntimeError(
            "Integration tests can only use agentos_test_db."
        )

    async_database_url = database_url.replace(
        "postgresql+psycopg://",
        "postgresql+asyncpg://",
        1,
    )

    engine = create_async_engine(
        async_database_url,
        pool_pre_ping=True,
    )

    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine) -> AsyncGenerator[AsyncSession]:
    async with test_engine.connect() as connection:
        outer_transaction = await connection.begin()

        session_factory = async_sessionmaker(
            bind=connection,
            class_=AsyncSession,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )

        async with session_factory() as session:
            try:
                yield session
            finally:
                await session.close()

        if outer_transaction.is_active:
            await outer_transaction.rollback()


@pytest_asyncio.fixture
async def client(db_session) -> AsyncGenerator[AsyncClient]:
    async def override_get_db():
        yield db_session

    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            yield test_client
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override
