import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.scheduler import (
    StaleExecutionRecoveryScheduler,
    get_scheduler,
    reset_scheduler,
)
from app.core.security import hash_password
from app.models.agent import Agent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.models.user import User
from app.services.execution_service.recovery import (
    RECOVERY_ADVISORY_LOCK_KEY,
    sweep_stale_executions,
)


@pytest.fixture(autouse=True)
def reset_global_scheduler():
    reset_scheduler()
    yield
    reset_scheduler()


def _scheduler(**overrides) -> StaleExecutionRecoveryScheduler:
    options = {
        "interval_seconds": 1000,
        "older_than_seconds": 900,
        "batch": 10,
    }
    options.update(overrides)
    return StaleExecutionRecoveryScheduler(**options)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def test_interval_must_be_positive():
    with pytest.raises(ValueError, match="interval_seconds"):
        StaleExecutionRecoveryScheduler(
            interval_seconds=0,
            older_than_seconds=900,
            batch=10,
        )


def test_get_scheduler_is_singleton():
    first = get_scheduler()

    assert get_scheduler() is first


@pytest.mark.asyncio
async def test_start_is_idempotent_and_no_duplicate_task():
    scheduler = _scheduler()

    await scheduler.start()
    first_task = scheduler._task

    await scheduler.start()

    # A second start must not spawn another loop.
    assert scheduler._task is first_task
    assert scheduler.is_running

    await scheduler.stop()
    assert scheduler.is_running is False


@pytest.mark.asyncio
async def test_stop_is_safe_when_not_started():
    scheduler = _scheduler()

    await scheduler.stop()

    assert scheduler.is_running is False


@pytest.mark.asyncio
async def test_start_stop_is_graceful():
    scheduler = _scheduler(interval_seconds=1000)

    await scheduler.start()
    assert scheduler.is_running

    await scheduler.stop()
    assert scheduler.is_running is False

    # The background task has fully finished after stop() returns.
    assert scheduler._task is None


# ---------------------------------------------------------------------------
# Advisory-lock guarded sweep
# ---------------------------------------------------------------------------


def _session_factory(engine):
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


@pytest.mark.asyncio
async def test_sweep_once_runs_injected_sweep(test_engine):
    calls = []

    async def fake_sweep(session, *, older_than_seconds, batch):
        calls.append((older_than_seconds, batch))
        return 3

    scheduler = _scheduler(
        older_than_seconds=900,
        batch=25,
        sweep=fake_sweep,
        session_factory=_session_factory(test_engine),
        engine_factory=test_engine,
    )

    recovered = await scheduler._sweep_once()

    assert recovered == 3
    assert calls == [(900, 25)]


@pytest.mark.asyncio
async def test_sweep_once_skips_when_lock_is_held(test_engine):
    calls = []

    async def fake_sweep(session, *, older_than_seconds, batch):
        calls.append(1)
        return 1

    scheduler = _scheduler(
        sweep=fake_sweep,
        session_factory=_session_factory(test_engine),
        engine_factory=test_engine,
    )

    async with test_engine.connect() as holder:
        acquired = await holder.scalar(
            text("SELECT pg_try_advisory_lock(:key)"),
            {"key": RECOVERY_ADVISORY_LOCK_KEY},
        )
        assert acquired is True

        try:
            recovered = await scheduler._sweep_once()
        finally:
            await holder.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": RECOVERY_ADVISORY_LOCK_KEY},
            )

    assert recovered == 0
    assert calls == []


@pytest.mark.asyncio
async def test_sweep_once_propagates_sweep_failure(test_engine):
    async def failing_sweep(session, *, older_than_seconds, batch):
        raise RuntimeError("transient failure")

    scheduler = _scheduler(
        interval_seconds=1000,
        sweep=failing_sweep,
        session_factory=_session_factory(test_engine),
        engine_factory=test_engine,
    )

    # A failing sweep must propagate to the loop guard (which logs and
    # continues) but never leave the scheduler in a crashed state.
    with pytest.raises(RuntimeError):
        await scheduler._sweep_once()


# ---------------------------------------------------------------------------
# Recovery semantics against the database
# ---------------------------------------------------------------------------


async def create_identity(db_session, organization):
    user = User(
        full_name="Recovery Tester",
        email=f"recovery-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="admin",
            is_active=True,
        )
    )
    await db_session.flush()

    return user


async def create_execution(
    db_session,
    organization,
    agent,
    tool,
    user,
    *,
    status,
    started_at,
    completed_at=None,
):
    execution = ToolExecution(
        organization_id=organization.id,
        agent_id=agent.id,
        tool_id=tool.id,
        requested_by=user.id,
        action="search",
        resource="public-web",
        permission_decision="allow",
        permission_reason="grant",
        status=status,
        input_hash="a" * 64,
        started_at=started_at,
        completed_at=completed_at,
    )
    db_session.add(execution)
    await db_session.flush()

    return execution


async def setup_recovery_context(db_session):
    organization = Organization(
        name="Recovery Organization",
        slug=f"recovery-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    admin = await create_identity(db_session, organization)
    agent = Agent(
        organization_id=organization.id,
        name=f"Recovery Agent {uuid.uuid4().hex[:8]}",
        agent_type="assistant",
        created_by=admin.id,
    )
    tool = Tool(
        organization_id=organization.id,
        name=f"Recovery Tool {uuid.uuid4().hex[:8]}",
        tool_type="search",
        configuration={},
        created_by=admin.id,
    )
    db_session.add_all([agent, tool])
    await db_session.flush()

    return organization, admin, agent, tool


@pytest.mark.asyncio
async def test_sweep_recovers_stale_and_preserves_completed(db_session):
    organization, admin, agent, tool = await setup_recovery_context(
        db_session
    )
    now = datetime.now(UTC)

    stale = await create_execution(
        db_session,
        organization,
        agent,
        tool,
        admin,
        status="running",
        started_at=now - timedelta(hours=1),
    )
    fresh = await create_execution(
        db_session,
        organization,
        agent,
        tool,
        admin,
        status="running",
        started_at=now,
    )
    completed = await create_execution(
        db_session,
        organization,
        agent,
        tool,
        admin,
        status="succeeded",
        started_at=now - timedelta(hours=1),
        completed_at=now - timedelta(hours=1) + timedelta(seconds=5),
    )

    recovered = await sweep_stale_executions(
        db_session,
        older_than_seconds=60,
        batch=100,
    )

    assert recovered == 1

    await db_session.refresh(stale)
    await db_session.refresh(fresh)
    await db_session.refresh(completed)

    assert stale.status == "failed"
    assert stale.error_code == "execution_timeout"
    assert stale.completed_at is not None
    # A recently started execution is left running.
    assert fresh.status == "running"
    assert fresh.error_code is None
    # A completed execution is never overwritten.
    assert completed.status == "succeeded"
    assert completed.error_code is None


@pytest.mark.asyncio
async def test_sweep_is_idempotent(db_session):
    organization, admin, agent, tool = await setup_recovery_context(
        db_session
    )

    await create_execution(
        db_session,
        organization,
        agent,
        tool,
        admin,
        status="running",
        started_at=datetime.now(UTC) - timedelta(hours=1),
    )

    first = await sweep_stale_executions(
        db_session, older_than_seconds=60, batch=100
    )
    second = await sweep_stale_executions(
        db_session, older_than_seconds=60, batch=100
    )

    assert first == 1
    assert second == 0
