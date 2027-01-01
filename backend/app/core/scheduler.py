"""Background scheduler for automatic stale-execution recovery.

Design notes
------------
* Runs as a single ``asyncio`` task started from the FastAPI lifespan.
* ``get_scheduler`` returns a process-wide singleton and ``start`` is
  idempotent, so a process can never host two sweep loops.
* Before each sweep the scheduler acquires a Postgres **advisory lock**. Lag
  between processes/hosts is therefore resolved by Postgres: only one
  instance performs a given sweep; the others skip that cycle. This makes the
  scheduler safe for multi-instance deployments that share one database.
* The sweep itself uses conditional updates, so even without the lock a
  finished execution is never overwritten.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import text

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.services.execution_service.recovery import (
    RECOVERY_ADVISORY_LOCK_KEY,
    sweep_stale_executions,
)

logger = logging.getLogger(__name__)

SweepCallable = Callable[..., Awaitable[int]]

_scheduler: "StaleExecutionRecoveryScheduler | None" = None


class StaleExecutionRecoveryScheduler:
    """Periodically recovers executions stuck in ``running``."""

    def __init__(
        self,
        *,
        interval_seconds: int,
        older_than_seconds: int,
        batch: int,
        sweep: SweepCallable | None = None,
        session_factory=AsyncSessionLocal,
        engine_factory=engine,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive.")

        self._interval_seconds = interval_seconds
        self._older_than_seconds = older_than_seconds
        self._batch = batch
        self._sweep = sweep or sweep_stale_executions
        self._session_factory = session_factory
        self._engine = engine_factory
        self._task: asyncio.Task | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        """Start the background loop once (idempotent)."""

        if self.is_running:
            return

        self._task = asyncio.create_task(self._run_forever())
        logger.info(
            "Stale execution recovery scheduler started "
            "(interval=%ss, timeout=%ss).",
            self._interval_seconds,
            self._older_than_seconds,
        )

    async def stop(self) -> None:
        """Cancel the background loop and wait for it to finish."""

        task = self._task
        if task is None:
            return

        self._task = None
        task.cancel()

        try:
            await task
        except asyncio.CancelledError:
            pass

        logger.info("Stale execution recovery scheduler stopped.")

    async def _run_forever(self) -> None:
        while True:
            await asyncio.sleep(self._interval_seconds)

            try:
                recovered = await self._sweep_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A failed sweep must never tear down the scheduler.
                logger.exception(
                    "Stale execution recovery sweep failed."
                )
                continue

            if recovered:
                logger.info(
                    "Recovered %s stale execution(s).",
                    recovered,
                )

    async def _sweep_once(self) -> int:
        """Run one sweep guarded by a Postgres advisory lock."""

        async with self._engine.connect() as lock_connection:
            acquired = await lock_connection.scalar(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": RECOVERY_ADVISORY_LOCK_KEY},
            )

            if not acquired:
                logger.debug(
                    "Stale recovery lock held by another instance; skipping."
                )
                return 0

            try:
                async with self._session_factory() as session:
                    return await self._sweep(
                        session,
                        older_than_seconds=self._older_than_seconds,
                        batch=self._batch,
                    )
            finally:
                await lock_connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": RECOVERY_ADVISORY_LOCK_KEY},
                )


def get_scheduler() -> StaleExecutionRecoveryScheduler:
    """Return the process-wide scheduler singleton."""

    global _scheduler

    if _scheduler is None:
        _scheduler = StaleExecutionRecoveryScheduler(
            interval_seconds=settings.STALE_RECOVERY_INTERVAL_SECONDS,
            older_than_seconds=settings.STALE_RECOVERY_TIMEOUT_SECONDS,
            batch=settings.STALE_RECOVERY_BATCH,
        )

    return _scheduler


def reset_scheduler() -> None:
    """Drop the singleton reference (used by tests)."""

    global _scheduler
    _scheduler = None
