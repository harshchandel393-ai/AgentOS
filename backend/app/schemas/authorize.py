from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

AuthorizationDecision = Literal["allow", "require_approval", "deny"]


class AuthorizationRequest(BaseModel):
    """A dry-run authorization query.

    Mirrors the fields of a tool execution request that influence the
    permission decision. It is evaluated against the current grants and
    policies and never creates an execution, approval, or audit record.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    agent_id: UUID
    tool_id: UUID
    action: str = Field(min_length=1, max_length=100)
    resource: str = Field(min_length=1, max_length=500)
    arguments: dict[str, Any] = Field(default_factory=dict)

    @field_validator("action", "resource")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("Value must not be blank")
        if any(ord(char) < 32 for char in value):
            raise ValueError("Control characters are not allowed")
        return value


class AuthorizationResponse(BaseModel):
    """The result of a dry-run authorization evaluation."""

    decision: AuthorizationDecision
    reason: str
    dry_run: bool = True
    rule_id: str | None = None
    agent_id: UUID
    tool_id: UUID
    action: str
    resource: str
