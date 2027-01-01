"""Tool registry API schemas (Blueprint §8.2).

The registry contract is the Blueprint's tool schema:

* ``adapter_key`` -- the registered adapter implementation;
* ``action`` -- the specific operation the tool exposes;
* ``risk`` -- the tool's risk classification;
* ``input_schema`` -- the accepted argument contract;
* ``enabled`` -- whether the tool may be used.

``adapter_key`` is accepted (and returned) alongside the legacy ``tool_type``
name, and ``enabled`` alongside the legacy ``status`` name, so existing
clients keep working while new clients use the Blueprint vocabulary.
"""

from typing import Any, Literal
from uuid import UUID

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from app.services.tool_registry import (
    RISK_LEVELS,
    InputSchemaError,
    validate_input_schema,
)

ToolStatus = Literal["active", "disabled"]

_RISK_MESSAGE = "risk must be one of: " + ", ".join(sorted(RISK_LEVELS))


def _normalize_token(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Value must not be blank")
    return normalized


def _normalize_risk(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in RISK_LEVELS:
        raise ValueError(_RISK_MESSAGE)
    return normalized


def _check_input_schema(value: dict[str, Any]) -> dict[str, Any]:
    try:
        validate_input_schema(value)
    except InputSchemaError as exc:
        raise ValueError(str(exc)) from exc
    return value


class ToolCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    adapter_key: str = Field(
        min_length=1,
        max_length=50,
        validation_alias=AliasChoices("adapter_key", "tool_type"),
    )
    action: str = Field(default="execute", min_length=1, max_length=50)
    risk: str = "medium"
    input_schema: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    configuration: dict[str, Any] = Field(default_factory=dict)

    @field_validator("adapter_key", "action")
    @classmethod
    def _validate_token(cls, value: str) -> str:
        return _normalize_token(value)

    @field_validator("risk")
    @classmethod
    def _validate_risk(cls, value: str) -> str:
        return _normalize_risk(value)

    @field_validator("input_schema")
    @classmethod
    def _validate_input_schema(
        cls,
        value: dict[str, Any],
    ) -> dict[str, Any]:
        return _check_input_schema(value)


class ToolUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    adapter_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=50,
        validation_alias=AliasChoices("adapter_key", "tool_type"),
    )
    action: str | None = Field(default=None, min_length=1, max_length=50)
    risk: str | None = None
    input_schema: dict[str, Any] | None = None
    enabled: bool | None = None
    configuration: dict[str, Any] | None = None
    status: ToolStatus | None = None

    @field_validator("adapter_key", "action")
    @classmethod
    def _validate_token(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_token(value)

    @field_validator("risk")
    @classmethod
    def _validate_risk(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_risk(value)

    @field_validator("input_schema")
    @classmethod
    def _validate_input_schema(
        cls,
        value: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if value is None:
            return None
        return _check_input_schema(value)


class ToolResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    description: str | None
    adapter_key: str
    tool_type: str
    action: str
    risk: str
    input_schema: dict[str, Any]
    configuration: dict[str, Any]
    status: str
    enabled: bool
    created_by: UUID
