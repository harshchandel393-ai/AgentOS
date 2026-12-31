from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict

from app.services.execution_service import gateway
from app.services.execution_service.gateway import (
    ExecutionGatewayValidationError,
    _validate_arguments,
)
from app.services.execution_service.handlers import HandlerRegistration
from app.services.execution_service.schemas import ToolExecutionRequest
from app.services.permission_engine import Decision, Effect


class ExampleArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    limit: int = 10


async def example_handler(arguments: dict) -> dict:
    return {"success": True}


@pytest.fixture
def registration():
    return HandlerRegistration(
        handler=example_handler,
        argument_model=ExampleArguments,
    )


def test_validate_arguments_accepts_valid_input(registration):
    result = _validate_arguments(
        registration,
        {"query": "hello", "limit": 5},
    )
    assert result == {"query": "hello", "limit": 5}


def test_validate_arguments_applies_defaults(registration):
    result = _validate_arguments(registration, {"query": "hello"})
    assert result == {"query": "hello", "limit": 10}


def test_validate_arguments_rejects_missing_required_field(registration):
    with pytest.raises(ExecutionGatewayValidationError):
        _validate_arguments(registration, {})


def test_validate_arguments_rejects_extra_fields(registration):
    with pytest.raises(ExecutionGatewayValidationError):
        _validate_arguments(
            registration,
            {"query": "hello", "unexpected": "value"},
        )


def test_validate_arguments_rejects_invalid_field_type(registration):
    with pytest.raises(ExecutionGatewayValidationError):
        _validate_arguments(
            registration,
            {"query": "hello", "limit": "not-an-integer"},
        )


def test_validate_arguments_rejects_non_finite_json_values(registration):
    with pytest.raises(ExecutionGatewayValidationError):
        _validate_arguments(
            registration,
            {"query": "hello", "limit": float("nan")},
        )


class FakeSession:
    def __init__(self):
        self.added = []
        self.committed = False
        self.rolled_back = False

    def add(self, item):
        self.added.append(item)

    async def flush(self):
        return None

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True

    async def scalar(self, query):
        return None


@pytest.mark.asyncio
async def test_deny_decision_blocks_execution_without_calling_handler(
    monkeypatch,
    registration,
):
    organization_id = uuid4()
    user_id = uuid4()
    agent = SimpleNamespace(id=uuid4())
    tool = SimpleNamespace(
        id=uuid4(),
        name="test-tool",
        tool_type="custom",
    )

    db = FakeSession()
    handler = AsyncMock(return_value={"success": True})
    registration = HandlerRegistration(
        handler=handler,
        argument_model=ExampleArguments,
    )

    monkeypatch.setattr(
        gateway,
        "load_execution_resources",
        AsyncMock(return_value=(agent, tool)),
    )
    monkeypatch.setattr(
        gateway,
        "resolve_tool_handler",
        lambda current_tool: registration,
    )
    monkeypatch.setattr(
        gateway,
        "evaluate_execution_permission",
        AsyncMock(return_value=Decision(Effect.DENY, "policy_denied")),
    )
    monkeypatch.setattr(
        gateway,
        "record_audit_event",
        AsyncMock(),
    )

    payload = ToolExecutionRequest(
        agent_id=agent.id,
        tool_id=tool.id,
        action="search",
        resource="public-data",
        arguments={"query": "hello"},
    )

    execution = await gateway.execute_tool_request(
        db,
        organization_id=organization_id,
        requested_by=user_id,
        payload=payload,
    )

    assert execution.status == "blocked"
    assert execution.permission_decision == "deny"
    assert execution.permission_reason == "policy_denied"
    assert db.committed
    handler.assert_not_awaited()

@pytest.mark.asyncio
async def test_approval_required_creates_approval_without_resolving_handler(
    monkeypatch,
):
    organization_id = uuid4()
    user_id = uuid4()
    agent = SimpleNamespace(id=uuid4())
    tool = SimpleNamespace(
        id=uuid4(),
        name="test-tool",
        tool_type="custom",
    )

    db = FakeSession()
    approval_creator = AsyncMock()

    monkeypatch.setattr(
        gateway,
        "load_execution_resources",
        AsyncMock(return_value=(agent, tool)),
    )
    monkeypatch.setattr(
        gateway,
        "evaluate_execution_permission",
        AsyncMock(
            return_value=Decision(
                Effect.REQUIRE_APPROVAL,
                "approval_required",
            )
        ),
    )
    monkeypatch.setattr(
        gateway,
        "create_approval_request",
        approval_creator,
    )
    monkeypatch.setattr(
        gateway,
        "record_audit_event",
        AsyncMock(),
    )

    def unexpected_handler_resolution(current_tool):
        raise AssertionError("Handler must not resolve before approval.")

    monkeypatch.setattr(
        gateway,
        "resolve_tool_handler",
        unexpected_handler_resolution,
    )

    payload = ToolExecutionRequest(
        agent_id=agent.id,
        tool_id=tool.id,
        action="search",
        resource="public-data",
        arguments={"query": "hello"},
    )

    execution = await gateway.execute_tool_request(
        db,
        organization_id=organization_id,
        requested_by=user_id,
        payload=payload,
    )

    assert execution.status == "awaiting_approval"
    assert execution.permission_decision == "require_approval"
    approval_creator.assert_awaited_once()
    assert db.committed
