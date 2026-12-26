from math import isfinite
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

PolicyEffect = Literal["require_approval", "deny"]
ConditionOperator = Literal["eq", "in", "not_in", "gt"]


class PolicyCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    field: str = Field(min_length=1, max_length=150)
    operator: ConditionOperator
    value: Any

    @model_validator(mode="after")
    def validate_value(self):
        if self.operator in {"in", "not_in"} and (
            not isinstance(self.value, list) or not self.value
        ):
            raise ValueError(
                "'in' and 'not_in' operators require a non-empty list."
            )

        if self.operator == "gt":
            if (
                isinstance(self.value, bool)
                or not isinstance(self.value, (int, float))
            ):
                raise ValueError(
                    "'gt' operator requires a numeric value."
                )

            if not isfinite(self.value):
                raise ValueError(
                    "'gt' operator requires a finite numeric value."
                )

        return self


class PolicyCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    effect: PolicyEffect
    tool_pattern: str = Field(default="*", min_length=1, max_length=150)
    resource_pattern: str = Field(default="*", min_length=1, max_length=500)
    priority: int = Field(default=100, ge=0)
    conditions: list[PolicyCondition] = Field(default_factory=list)


class PolicyUpdate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    effect: PolicyEffect | None = None
    tool_pattern: str | None = Field(default=None, min_length=1, max_length=150)
    resource_pattern: str | None = Field(default=None, min_length=1, max_length=500)
    priority: int | None = Field(default=None, ge=0)
    conditions: list[PolicyCondition] | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_update(self):
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")

        nullable_fields = {"description"}

        for field_name in self.model_fields_set:
            if (
                field_name not in nullable_fields
                and getattr(self, field_name) is None
            ):
                raise ValueError(f"'{field_name}' cannot be null.")

        return self


class PolicyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    description: str | None
    effect: PolicyEffect
    tool_pattern: str
    resource_pattern: str
    priority: int
    conditions: list[dict[str, Any]]
    is_active: bool
    created_by: UUID