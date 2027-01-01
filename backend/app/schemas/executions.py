import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ExecutionStatus = Literal[
    "pending",
    "running",
    "blocked",
    "awaiting_approval",
    "succeeded",
    "failed",
]

PermissionDecision = Literal["allow", "require_approval", "deny"]


class ToolExecutionRequest(BaseModel):
    """Validated, client-supplied tool execution request."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    agent_id: UUID
    tool_id: UUID
    action: str = Field(min_length=1, max_length=100)
    resource: str = Field(min_length=1, max_length=500)
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
    )

    @field_validator("action", "resource")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("Value must not be blank")
        if any(ord(char) < 32 for char in value):
            raise ValueError("Control characters are not allowed")
        return value

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value: str | None) -> str | None:
        if value is not None:
            if not value.strip():
                raise ValueError("Idempotency key must not be blank")
            if not re.fullmatch(r"[A-Za-z0-9._:-]+", value):
                raise ValueError(
                    "Idempotency key contains unsupported characters"
                )
        return value


class ExecutionContinuationRequest(BaseModel):
    """Request body used to resume an already approved execution."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolExecutionResponse(BaseModel):
    """Safe, client-facing view of a tool execution record.

    Raw arguments, handler output, credentials and internal exceptions are
    never serialized here.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    agent_id: UUID
    tool_id: UUID
    action: str
    resource: str
    permission_decision: PermissionDecision
    permission_reason: str
    status: ExecutionStatus
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class StaleExecutionRecoveryResponse(BaseModel):
    """Result of a stale-execution recovery sweep."""

    recovered_count: int
    executions: list[ToolExecutionResponse]
