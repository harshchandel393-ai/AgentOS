"""Unit tests for the tool-registry validation module (Blueprint §8.2).

These tests exercise the pure validation helpers directly: adapter/action
catalog checks, the safe JSON-Schema subset accepted as ``input_schema`` and
the argument validator that enforces a schema at execution time. Nothing here
touches the database.
"""

import pytest

from app.services.tool_registry import (
    APPROVAL_RISK_LEVELS,
    DEFAULT_ACTION,
    RISK_LEVELS,
    InputSchemaError,
    ToolRegistryValidationError,
    is_known_adapter,
    supported_actions,
    validate_adapter_action,
    validate_arguments_against_schema,
    validate_input_schema,
)

# ---------------------------------------------------------------------------
# Adapter catalog
# ---------------------------------------------------------------------------


def test_known_adapters_are_recognised():
    assert is_known_adapter("web_search") is True
    assert is_known_adapter("calculator") is True
    assert is_known_adapter("custom") is True


def test_unknown_adapters_are_rejected():
    assert is_known_adapter("not-an-adapter") is False
    assert supported_actions("not-an-adapter") == frozenset()


def test_supported_actions_are_the_default_action():
    assert supported_actions("http") == frozenset({DEFAULT_ACTION})


def test_validate_adapter_action_accepts_valid_pair():
    validate_adapter_action("web_search", DEFAULT_ACTION)


@pytest.mark.parametrize(
    ("adapter_key", "action"),
    [
        ("unknown-adapter", DEFAULT_ACTION),
        ("web_search", "delete"),
        ("", DEFAULT_ACTION),
        ("web_search", ""),
        ("web_search", "   "),
        (None, DEFAULT_ACTION),
        ("web_search", None),
    ],
)
def test_validate_adapter_action_rejects_invalid_pairs(adapter_key, action):
    with pytest.raises(ToolRegistryValidationError):
        validate_adapter_action(adapter_key, action)


def test_risk_vocabulary_is_stable():
    assert RISK_LEVELS == frozenset({"low", "medium", "high", "critical"})
    assert APPROVAL_RISK_LEVELS <= RISK_LEVELS


# ---------------------------------------------------------------------------
# input_schema validation
# ---------------------------------------------------------------------------


def test_empty_schema_is_accepted():
    validate_input_schema({})


def test_valid_object_schema_is_accepted():
    validate_input_schema(
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["query"],
            "additionalProperties": False,
        }
    )


@pytest.mark.parametrize(
    "schema",
    [
        "not-an-object",
        [],
        42,
        None,
    ],
)
def test_non_object_schema_is_rejected(schema):
    with pytest.raises(InputSchemaError):
        validate_input_schema(schema)


@pytest.mark.parametrize(
    "schema",
    [
        {"$ref": "https://example.com/schema.json"},
        {"allOf": [{"type": "string"}]},
        {"oneOf": [{"type": "string"}]},
        {"not": {"type": "string"}},
        {"default": {"type": "string"}},
        {"properties": {"x": {"title": "X"}}},
    ],
)
def test_unsupported_keywords_are_rejected(schema):
    with pytest.raises(InputSchemaError):
        validate_input_schema(schema)


def test_unsupported_type_is_rejected():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "object", "properties": {"x": {"type": "date"}}})


def test_root_must_describe_an_object():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "string"})


def test_properties_require_object_type():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "array", "properties": {"x": {"type": "string"}}})


def test_required_must_be_a_list_of_names():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "object", "required": "query"})


def test_required_must_not_contain_duplicates():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "object", "required": ["a", "a"]})


def test_additional_properties_must_be_boolean():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "object", "additionalProperties": "no"})


def test_items_require_array_type():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "object", "items": {"type": "string"}})


def test_enum_must_be_a_non_empty_list():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "string", "enum": []})


def test_enum_values_must_be_scalars():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "object", "enum": [{"a": 1}]})


def test_enum_values_must_be_finite():
    with pytest.raises(InputSchemaError):
        validate_input_schema({"type": "number", "enum": [float("inf")]})


def test_excessively_deep_schema_is_rejected():
    schema: dict = {"type": "string"}
    for _ in range(40):
        schema = {"type": "object", "properties": {"x": schema}}

    with pytest.raises(InputSchemaError):
        validate_input_schema(schema)


# ---------------------------------------------------------------------------
# Argument validation against a schema
# ---------------------------------------------------------------------------


def test_empty_schema_accepts_arbitrary_arguments():
    validate_arguments_against_schema({}, {"anything": [1, 2, 3], "else": None})


def test_non_object_arguments_are_rejected():
    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema({"type": "object"}, ["not", "an", "object"])


def test_missing_required_argument_is_rejected():
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }
    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema(schema, {"limit": 1})


def test_additional_properties_false_rejects_unexpected_argument():
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "additionalProperties": False,
    }
    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema(schema, {"query": "x", "extra": True})


@pytest.mark.parametrize(
    ("declared_type", "good", "bad"),
    [
        ("string", "text", 1),
        ("integer", 5, "5"),
        ("number", 1.5, "1.5"),
        ("boolean", True, "true"),
        ("null", None, "null"),
    ],
)
def test_argument_types_are_enforced(declared_type, good, bad):
    schema = {"type": "object", "properties": {"value": {"type": declared_type}}}

    validate_arguments_against_schema(schema, {"value": good})

    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema(schema, {"value": bad})


def test_boolean_is_not_an_integer_argument():
    schema = {"type": "object", "properties": {"value": {"type": "integer"}}}
    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema(schema, {"value": True})


def test_enum_membership_is_type_aware():
    schema = {"type": "object", "properties": {"value": {"enum": [1, 2, 3]}}}

    validate_arguments_against_schema(schema, {"value": 2})

    # ``True`` must never match the integer ``1``.
    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema(schema, {"value": True})


def test_array_items_are_validated():
    schema = {
        "type": "object",
        "properties": {
            "tags": {"type": "array", "items": {"type": "string"}},
        },
    }
    validate_arguments_against_schema(schema, {"tags": ["a", "b"]})

    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema(schema, {"tags": ["a", 1]})


def test_nested_object_is_validated_recursively():
    schema = {
        "type": "object",
        "properties": {
            "filter": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    }
    validate_arguments_against_schema(schema, {"filter": {"name": "x"}})

    with pytest.raises(InputSchemaError):
        validate_arguments_against_schema(schema, {"filter": {}})
