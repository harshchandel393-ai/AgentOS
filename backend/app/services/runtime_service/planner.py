"""Structured agent plans and their validation.

The model is asked for a single JSON object per turn. Everything it produces
is re-validated here before it can influence a tool execution: a malformed or
over-large plan is rejected rather than passed downstream.
"""

import json
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_ARGUMENTS_BYTES = 16_384
MAX_FINAL_RESPONSE_CHARS = 8_000
MAX_TOOL_NAME_LENGTH = 150
MAX_REASONING_CHARS = 2_000


class PlanValidationError(ValueError):
    """Raised when a model plan is invalid or unsafe."""


class AgentPlan(BaseModel):
    """The raw structured plan requested from the provider.

    ``reasoning`` is never persisted or exposed; it exists only so the model
    has a place to emit a short private note that is discarded.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type: Literal["tool_call", "final"]
    tool: str | None = Field(default=None, max_length=MAX_TOOL_NAME_LENGTH)
    arguments: dict[str, Any] = Field(default_factory=dict)
    response: str | None = Field(
        default=None,
        max_length=MAX_FINAL_RESPONSE_CHARS,
    )
    reasoning: str | None = Field(
        default=None,
        max_length=MAX_REASONING_CHARS,
    )


@dataclass(frozen=True)
class PlannedToolCall:
    tool: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class PlannedFinal:
    response: str


def validate_plan(plan: AgentPlan) -> PlannedToolCall | PlannedFinal:
    """Validate a structured plan and normalize it into an action."""

    if not isinstance(plan, AgentPlan):
        raise PlanValidationError(
            "The plan must be a structured plan object."
        )

    if plan.type == "final":
        response = (plan.response or "").strip()

        if not response:
            raise PlanValidationError(
                "A final plan must include a non-empty response."
            )

        return PlannedFinal(response=response)

    tool = (plan.tool or "").strip()

    if not tool:
        raise PlanValidationError("A tool call must name a tool.")

    if any(ord(char) < 32 for char in tool):
        raise PlanValidationError(
            "The tool name contains control characters."
        )

    arguments = plan.arguments

    if not isinstance(arguments, dict):
        raise PlanValidationError("Tool arguments must be an object.")

    try:
        encoded = json.dumps(
            arguments,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise PlanValidationError(
            "Tool arguments must be valid JSON data."
        ) from exc

    if len(encoded.encode("utf-8")) > MAX_ARGUMENTS_BYTES:
        raise PlanValidationError(
            "Tool arguments exceed the maximum allowed size."
        )

    return PlannedToolCall(tool=tool, arguments=arguments)


def plan_schema_hint() -> str:
    """Return a compact schema description used in the model prompt."""

    return json.dumps(AgentPlan.model_json_schema(), separators=(",", ":"))
