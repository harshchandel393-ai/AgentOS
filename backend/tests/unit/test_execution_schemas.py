from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.services.execution_service.schemas import ToolExecutionRequest


def valid_payload():
    return {
        "agent_id": uuid4(),
        "tool_id": uuid4(),
        "action": "search",
        "resource": "public-web",
        "arguments": {"query": "AgentOS"},
    }


def test_valid_execution_request():
    request = ToolExecutionRequest(**valid_payload())

    assert request.action == "search"
    assert request.resource == "public-web"
    assert request.arguments == {"query": "AgentOS"}
    assert request.idempotency_key is None


def test_execution_request_accepts_idempotency_key():
    payload = valid_payload()
    payload["idempotency_key"] = "request-123:attempt_1"

    request = ToolExecutionRequest(**payload)

    assert request.idempotency_key == "request-123:attempt_1"


@pytest.mark.parametrize("field", ["action", "resource"])
@pytest.mark.parametrize("value", ["", "   "])
def test_execution_request_rejects_blank_action_and_resource(field, value):
    payload = valid_payload()
    payload[field] = value

    with pytest.raises(ValidationError):
        ToolExecutionRequest(**payload)


def test_execution_request_rejects_invalid_agent_uuid():
    payload = valid_payload()
    payload["agent_id"] = "not-a-uuid"

    with pytest.raises(ValidationError):
        ToolExecutionRequest(**payload)


def test_execution_request_rejects_invalid_tool_uuid():
    payload = valid_payload()
    payload["tool_id"] = "not-a-uuid"

    with pytest.raises(ValidationError):
        ToolExecutionRequest(**payload)


@pytest.mark.parametrize(
    "key",
    ["", "   ", "invalid key", "key/with/slash", "key@invalid"],
)
def test_execution_request_rejects_invalid_idempotency_key(key):
    payload = valid_payload()
    payload["idempotency_key"] = key

    with pytest.raises(ValidationError):
        ToolExecutionRequest(**payload)


def test_execution_request_rejects_unknown_fields():
    payload = valid_payload()
    payload["organization_id"] = str(uuid4())

    with pytest.raises(ValidationError):
        ToolExecutionRequest(**payload)


def test_execution_request_defaults_arguments_to_empty_dict():
    payload = valid_payload()
    del payload["arguments"]

    request = ToolExecutionRequest(**payload)

    assert request.arguments == {}
