from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AgentType = Literal["research", "finance", "email", "custom"]
AgentStatus = Literal["active", "disabled"]


class AgentCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    agent_type: AgentType


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    status: AgentStatus | None = None


class AgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    description: str | None
    agent_type: str
    status: str
    created_by: UUID
