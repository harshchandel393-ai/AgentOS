"""Unit tests for structured plan validation."""

import json

import pytest
from pydantic import ValidationError

from app.services.runtime_service.planner import (
    MAX_ARGUMENTS_BYTES,
    MAX_FINAL_RESPONSE_CHARS,
    MAX_REASONING_CHARS,
    MAX_TOOL_NAME_LENGTH,
    AgentPlan,
    PlannedFinal,
    PlannedToolCall,
    PlanValidationError,
    plan_schema_hint,
    validate_plan,
)


def test_schema_hint_is_valid_json():
    hint = json.loads(plan_schema_hint())

    assert hint["type"] == "object"
    assert "type" in hint["properties"]


def test_valid_tool_call_is_normalized():
    plan = AgentPlan(type="tool_call", tool="calculator", arguments={"a": 1})

    planned = validate_plan(plan)

    assert planned == PlannedToolCall(tool="calculator", arguments={"a": 1})


def test_valid_final_is_normalized_and_trimmed():
    plan = AgentPlan(type="final", response="  the answer  ")

    planned = validate_plan(plan)

    assert planned == PlannedFinal(response="the answer")


def test_tool_name_is_trimmed():
    plan = AgentPlan(type="tool_call", tool="  calculator  ")

    planned = validate_plan(plan)

    assert isinstance(planned, PlannedToolCall)
    assert planned.tool == "calculator"


@pytest.mark.parametrize("response", ["", "   ", "\n\t "])
def test_final_requires_a_non_empty_response(response):
    plan = AgentPlan(type="final", response=response)

    with pytest.raises(PlanValidationError):
        validate_plan(plan)


@pytest.mark.parametrize("tool", ["", "   "])
def test_tool_call_requires_a_tool_name(tool):
    plan = AgentPlan(type="tool_call", tool=tool)

    with pytest.raises(PlanValidationError):
        validate_plan(plan)


def test_tool_name_with_control_characters_is_rejected():
    plan = AgentPlan(type="tool_call", tool="calc\u0000ulator")

    with pytest.raises(PlanValidationError):
        validate_plan(plan)


def test_oversized_arguments_are_rejected():
    plan = AgentPlan(
        type="tool_call",
        tool="calculator",
        arguments={"expression": "1" * (MAX_ARGUMENTS_BYTES + 1)},
    )

    with pytest.raises(PlanValidationError):
        validate_plan(plan)


def test_arguments_at_the_limit_are_accepted():
    payload = "1" * 100
    plan = AgentPlan(
        type="tool_call",
        tool="calculator",
        arguments={"expression": payload},
    )

    planned = validate_plan(plan)

    assert isinstance(planned, PlannedToolCall)


def test_non_plan_object_is_rejected():
    with pytest.raises(PlanValidationError):
        validate_plan({"type": "final", "response": "hi"})


def test_extra_fields_are_forbidden():
    with pytest.raises(ValidationError):
        AgentPlan(type="final", response="hi", surprise="nope")


def test_reasoning_and_response_lengths_are_bounded():
    with pytest.raises(ValidationError):
        AgentPlan(
            type="final",
            response="x" * (MAX_FINAL_RESPONSE_CHARS + 1),
        )

    with pytest.raises(ValidationError):
        AgentPlan(
            type="final",
            response="ok",
            reasoning="y" * (MAX_REASONING_CHARS + 1),
        )


def test_tool_name_length_is_bounded():
    with pytest.raises(ValidationError):
        AgentPlan(
            type="tool_call",
            tool="t" * (MAX_TOOL_NAME_LENGTH + 1),
        )
