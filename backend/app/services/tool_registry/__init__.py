"""Tool-registry validation for the Blueprint §8.2 tool schema.

This module is the single source of truth for the pieces of the tool contract
that the ORM model and the API schemas share:

* adapter/action validation against the registered adapter catalog;
* the risk classification vocabulary and the subset of risk levels that force
  human approval;
* the *safe, data-only* JSON-Schema subset accepted as a tool ``input_schema``
  and the validator that checks execution arguments against it.

Nothing here executes code, resolves references or evaluates expressions. The
accepted schema vocabulary is a small, fixed allow-list and the validator only
compares plain JSON values, so a stored ``input_schema`` can never introduce
executable behaviour.
"""

import math
from typing import Any

from app.tools import (
    ADAPTER_SUPPORTED_ACTIONS,
    DEFAULT_ACTION,
    TOOL_ADAPTER_KEYS,
)

# Risk classifications accepted for ``tools.risk`` (Blueprint §8.2).
RISK_LEVELS: frozenset[str] = frozenset(
    {"low", "medium", "high", "critical"}
)

# Risk levels that escalate an otherwise-ALLOWed execution into one that
# requires human approval. A DENY is never relaxed; only ALLOW is escalated.
APPROVAL_RISK_LEVELS: frozenset[str] = frozenset({"high", "critical"})

# The supported ``input_schema`` vocabulary. Any other keyword is rejected so
# a schema can never smuggle in references, remote documents or composition
# operators that would need a full JSON-Schema engine (and, transitively,
# network or code execution) to evaluate.
SCHEMA_KEYWORDS: frozenset[str] = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
    }
)

JSON_TYPES: frozenset[str] = frozenset(
    {"object", "array", "string", "integer", "number", "boolean", "null"}
)

MAX_SCHEMA_DEPTH = 16
MAX_SCHEMA_PROPERTIES = 200
MAX_ENUM_VALUES = 100


class ToolRegistryValidationError(Exception):
    """Raised when a tool definition is not valid for the registry."""


class InputSchemaError(ToolRegistryValidationError):
    """Raised when an ``input_schema`` is malformed or unsupported."""


def is_known_adapter(adapter_key: str) -> bool:
    """Return ``True`` when ``adapter_key`` names a registered adapter."""

    return adapter_key in TOOL_ADAPTER_KEYS


def supported_actions(adapter_key: str) -> frozenset[str]:
    """Return the actions the adapter exposes (empty when unknown)."""

    return ADAPTER_SUPPORTED_ACTIONS.get(adapter_key, frozenset())


def validate_adapter_action(adapter_key: Any, action: Any) -> None:
    """Validate an ``(adapter_key, action)`` pair against the adapter catalog.

    Raises :class:`ToolRegistryValidationError` for an unknown adapter or an
    action the adapter does not expose.
    """

    if not isinstance(adapter_key, str) or not adapter_key:
        raise ToolRegistryValidationError("adapter_key is required.")

    if not is_known_adapter(adapter_key):
        raise ToolRegistryValidationError(
            "Unknown adapter_key. Choose a registered adapter."
        )

    if not isinstance(action, str) or not action.strip():
        raise ToolRegistryValidationError("action must not be blank.")

    if action not in supported_actions(adapter_key):
        raise ToolRegistryValidationError(
            "action is not supported by this adapter."
        )


def _declared_type(schema: dict[str, Any]) -> str | None:
    declared = schema.get("type")

    if declared is None:
        return None

    if not isinstance(declared, str) or declared not in JSON_TYPES:
        raise InputSchemaError("input_schema declares an unsupported type.")

    return declared


def validate_input_schema(schema: Any) -> None:
    """Validate that ``schema`` is a well-formed, safe object schema.

    Raises :class:`InputSchemaError` for anything outside the supported
    subset.
    """

    if not isinstance(schema, dict):
        raise InputSchemaError("input_schema must be a JSON object.")

    _validate_subschema(schema, depth=0, root=True)


def _validate_subschema(
    schema: Any,
    *,
    depth: int,
    root: bool = False,
) -> None:
    if depth > MAX_SCHEMA_DEPTH:
        raise InputSchemaError("input_schema is nested too deeply.")

    if not isinstance(schema, dict):
        raise InputSchemaError("Each input_schema entry must be an object.")

    unexpected = set(schema) - SCHEMA_KEYWORDS

    if unexpected:
        raise InputSchemaError(
            "input_schema uses unsupported keyword(s): "
            + ", ".join(sorted(str(key) for key in unexpected))
            + "."
        )

    declared_type = _declared_type(schema)

    if root and declared_type not in (None, "object"):
        raise InputSchemaError("input_schema must describe an object.")

    properties = schema.get("properties")

    if properties is not None:
        if declared_type not in (None, "object"):
            raise InputSchemaError(
                "input_schema 'properties' requires type 'object'."
            )

        if not isinstance(properties, dict):
            raise InputSchemaError(
                "input_schema 'properties' must be an object."
            )

        if len(properties) > MAX_SCHEMA_PROPERTIES:
            raise InputSchemaError(
                "input_schema declares too many properties."
            )

        for subschema in properties.values():
            _validate_subschema(subschema, depth=depth + 1)

    required = schema.get("required")

    if required is not None:
        if not isinstance(required, list) or not all(
            isinstance(item, str) and item for item in required
        ):
            raise InputSchemaError(
                "input_schema 'required' must be a list of names."
            )

        if len(set(required)) != len(required):
            raise InputSchemaError(
                "input_schema 'required' contains duplicates."
            )

    additional = schema.get("additionalProperties")

    if additional is not None and not isinstance(additional, bool):
        raise InputSchemaError(
            "input_schema 'additionalProperties' must be a boolean."
        )

    items = schema.get("items")

    if items is not None:
        if declared_type not in (None, "array"):
            raise InputSchemaError(
                "input_schema 'items' requires type 'array'."
            )

        _validate_subschema(items, depth=depth + 1)

    enum = schema.get("enum")

    if enum is not None:
        if not isinstance(enum, list) or not enum:
            raise InputSchemaError(
                "input_schema 'enum' must be a non-empty list."
            )

        if len(enum) > MAX_ENUM_VALUES:
            raise InputSchemaError(
                "input_schema 'enum' declares too many values."
            )

        for value in enum:
            if isinstance(value, (dict, list)):
                raise InputSchemaError(
                    "input_schema 'enum' values must be scalars."
                )

            if isinstance(value, float) and not _is_finite(value):
                raise InputSchemaError(
                    "input_schema 'enum' values must be finite."
                )


def _is_finite(value: float) -> bool:
    return math.isfinite(value)


def _enum_contains(enum: list[Any], value: Any) -> bool:
    """Type-aware membership so ``True`` never matches ``1``."""

    for candidate in enum:
        if isinstance(candidate, bool) != isinstance(value, bool):
            continue

        if isinstance(candidate, (int, float)) and isinstance(
            value, (int, float)
        ):
            if candidate == value:
                return True
            continue

        if type(candidate) is type(value) and candidate == value:
            return True

    return False


def validate_arguments_against_schema(schema: Any, arguments: Any) -> None:
    """Validate execution ``arguments`` against a tool ``input_schema``.

    Both the schema and the arguments are untrusted data. The schema is
    re-validated first (defence in depth for rows written outside the API);
    the validator then only compares plain JSON values and never resolves,
    evaluates or executes anything from the schema.

    Raises :class:`InputSchemaError` when the arguments do not conform.
    """

    if not isinstance(arguments, dict):
        raise InputSchemaError("Tool arguments must be a JSON object.")

    validate_input_schema(schema)

    _validate_value(schema, arguments, depth=0)


def _validate_value(schema: dict[str, Any], value: Any, *, depth: int) -> None:
    if depth > MAX_SCHEMA_DEPTH:
        raise InputSchemaError("Tool arguments are nested too deeply.")

    enum = schema.get("enum")

    if enum is not None and not _enum_contains(enum, value):
        raise InputSchemaError("A tool argument is not an allowed value.")

    declared_type = schema.get("type")

    if declared_type is None:
        return

    if declared_type == "object":
        if not isinstance(value, dict):
            raise InputSchemaError("A tool argument must be an object.")
        _validate_object(schema, value, depth=depth)
    elif declared_type == "array":
        if not isinstance(value, list):
            raise InputSchemaError("A tool argument must be an array.")

        items = schema.get("items")

        if isinstance(items, dict):
            for item in value:
                _validate_value(items, item, depth=depth + 1)
    elif declared_type == "string":
        if not isinstance(value, str):
            raise InputSchemaError("A tool argument must be a string.")
    elif declared_type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise InputSchemaError("A tool argument must be an integer.")
    elif declared_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InputSchemaError("A tool argument must be a number.")

        if not _is_finite(float(value)):
            raise InputSchemaError("A tool argument must be finite.")
    elif declared_type == "boolean":
        if not isinstance(value, bool):
            raise InputSchemaError("A tool argument must be a boolean.")
    elif declared_type == "null" and value is not None:
        raise InputSchemaError("A tool argument must be null.")


def _validate_object(
    schema: dict[str, Any],
    value: dict[str, Any],
    *,
    depth: int,
) -> None:
    properties = schema.get("properties")

    if not isinstance(properties, dict):
        properties = {}

    required = schema.get("required")

    if isinstance(required, list):
        for name in required:
            if name not in value:
                raise InputSchemaError(
                    "A required tool argument is missing."
                )

    additional_allowed = schema.get("additionalProperties", True)

    for name, item in value.items():
        if name in properties:
            _validate_value(properties[name], item, depth=depth + 1)
        elif additional_allowed is False:
            raise InputSchemaError(
                "Tool arguments contain an unexpected field."
            )


__all__ = [
    "APPROVAL_RISK_LEVELS",
    "DEFAULT_ACTION",
    "RISK_LEVELS",
    "InputSchemaError",
    "ToolRegistryValidationError",
    "is_known_adapter",
    "supported_actions",
    "validate_adapter_action",
    "validate_arguments_against_schema",
    "validate_input_schema",
]
