from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.endpoints.agents import router as agents_router
from app.api.v1.endpoints.analytics import router as analytics_router
from app.api.v1.endpoints.approvals import router as approvals_router
from app.api.v1.endpoints.audit import router as audit_router
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.authorize import router as authorize_router
from app.api.v1.endpoints.evaluations import router as evaluations_router
from app.api.v1.endpoints.executions import router as executions_router
from app.api.v1.endpoints.memberships import router as memberships_router
from app.api.v1.endpoints.permissions import router as permissions_router
from app.api.v1.endpoints.policies import router as policies_router
from app.api.v1.endpoints.runtime import (
    conversations_router,
    tasks_router,
)
from app.api.v1.endpoints.security import router as security_router
from app.api.v1.endpoints.tools import router as tools_router
from app.api.v1.health import router as health_router
from app.core.config import settings
from app.core.database import close_db
from app.core.errors import RequestIDMiddleware, register_error_handlers
from app.core.scheduler import get_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start/stop background services around the application lifetime."""

    scheduler = None

    if settings.STALE_RECOVERY_ENABLED:
        scheduler = get_scheduler()
        await scheduler.start()

    try:
        yield
    finally:
        if scheduler is not None:
            await scheduler.stop()

        await close_db()


app = FastAPI(
    title="AgentOS API",
    description="AI Agent Governance and Control Platform",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(RequestIDMiddleware)
register_error_handlers(app)

app.include_router(health_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(authorize_router, prefix="/api/v1")
app.include_router(agents_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")
app.include_router(executions_router, prefix="/api/v1")
app.include_router(audit_router, prefix="/api/v1")
app.include_router(security_router, prefix="/api/v1")
app.include_router(memberships_router, prefix="/api/v1")
app.include_router(tools_router, prefix="/api/v1")
app.include_router(permissions_router, prefix="/api/v1")
app.include_router(policies_router, prefix="/api/v1")
app.include_router(conversations_router, prefix="/api/v1")
app.include_router(tasks_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(evaluations_router, prefix="/api/v1")


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "message": "Welcome to AgentOS",
        "documentation": "/docs",
    }
