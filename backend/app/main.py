from fastapi import FastAPI

from app.api.v1.endpoints.agents import router as agents_router
from app.api.v1.endpoints.approvals import router as approvals_router
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.executions import router as executions_router
from app.api.v1.endpoints.permissions import router as permissions_router
from app.api.v1.endpoints.policies import router as policies_router
from app.api.v1.endpoints.tools import router as tools_router
from app.api.v1.health import router as health_router

app = FastAPI(
    title="AgentOS API",
    description="AI Agent Governance and Control Platform",
    version="0.1.0",
)

app.include_router(health_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(agents_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")
app.include_router(executions_router, prefix="/api/v1")
app.include_router(tools_router, prefix="/api/v1")
app.include_router(permissions_router, prefix="/api/v1")
app.include_router(policies_router, prefix="/api/v1")


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "message": "Welcome to AgentOS",
        "documentation": "/docs",
    }
