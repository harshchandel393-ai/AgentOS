from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ToolType = Literal[
    "web_search",
    "database",
    "email",
    "http",
    "custom",
]

ToolStatus = Literal["active", "disabled"]


class ToolCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    tool_type: ToolType
    configuration: dict[str, Any] = Field(default_factory=dict)


class ToolUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    configuration: dict[str, Any] | None = None
    status: ToolStatus | None = None


class ToolResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    description: str | None
    tool_type: str
    configuration: dict[str, Any]
    status: str
    created_by: UUID
