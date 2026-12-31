from uuid import uuid4

import pytest

from app.services.execution_service.fingerprint import (
    fingerprint_arguments,
    fingerprint_execution_request,
    validate_handler_output,
)


def make_request(**overrides):
    request = {
        "organization_id": uuid4(),
        "agent_id": uuid4(),
        "tool_id": uuid4(),
        "action": "search",
        "resource": "weather",
        "arguments": {"query": "weather", "limit": 5},
    }
    request.update(overrides)
    return request


def test_same_arguments_produce_same_fingerprint():
    arguments = {"query": "weather", "limit": 5}

    assert fingerprint_arguments(arguments) == fingerprint_arguments(arguments)


def test_dictionary_key_order_does_not_change_fingerprint():
    first = {"query": "weather", "options": {"limit": 5, "language": "en"}}
    second = {"options": {"language": "en", "limit": 5}, "query": "weather"}

    assert fingerprint_arguments(first) == fingerprint_arguments(second)


def test_different_arguments_produce_different_fingerprints():
    assert fingerprint_arguments({"query": "weather"}) != fingerprint_arguments(
        {"query": "news"}
    )


def test_non_dictionary_arguments_are_rejected():
    with pytest.raises(TypeError):
        fingerprint_arguments(["not", "a", "dictionary"])


@pytest.mark.parametrize(
    "arguments",
    [
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": object()},
    ],
)
def test_non_json_values_are_rejected(arguments):
    with pytest.raises(ValueError, match="valid JSON"):
        fingerprint_arguments(arguments)


def test_oversized_arguments_are_rejected():
    with pytest.raises(ValueError, match="maximum allowed size"):
        fingerprint_arguments({"payload": "x" * 65_536})


def test_same_execution_request_produces_same_fingerprint():
    request = make_request()

    assert fingerprint_execution_request(
        **request
    ) == fingerprint_execution_request(**request)


@pytest.mark.parametrize(
    "field",
    [
        "organization_id",
        "agent_id",
        "tool_id",
        "action",
        "resource",
        "arguments",
    ],
)
def test_changing_any_execution_request_field_changes_fingerprint(field):
    request = make_request()
    changed = request.copy()

    if field in {"organization_id", "agent_id", "tool_id"}:
        changed[field] = uuid4()
    elif field == "arguments":
        changed[field] = {"query": "different"}
    else:
        changed[field] = f"different_{request[field]}"

    assert fingerprint_execution_request(
        **request
    ) != fingerprint_execution_request(**changed)


def test_execution_fingerprint_ignores_nested_dictionary_key_order():
    request = make_request(
        arguments={"options": {"limit": 5, "language": "en"}}
    )
    reordered = {
        **request,
        "arguments": {"options": {"language": "en", "limit": 5}},
    }

    assert fingerprint_execution_request(
        **request
    ) == fingerprint_execution_request(**reordered)


def test_valid_handler_output_returns_safe_metadata():
    metadata = validate_handler_output({"status": "ok", "count": 2})

    assert metadata == {"result_type": "object", "result_field_count": 2}


@pytest.mark.parametrize(
    "result",
    [
        ["not", "an", "object"],
        "raw-string-output",
        42,
        None,
    ],
)
def test_non_object_handler_output_is_rejected(result):
    with pytest.raises(TypeError, match="JSON object"):
        validate_handler_output(result)


@pytest.mark.parametrize(
    "result",
    [
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": object()},
    ],
)
def test_non_json_handler_output_is_rejected(result):
    with pytest.raises(ValueError):
        validate_handler_output(result)


def test_oversized_handler_output_is_rejected():
    with pytest.raises(ValueError, match="maximum allowed size"):
        validate_handler_output({"payload": "x" * 65_536})
