import pytest
from pydantic import BaseModel, ConfigDict

from app.models.tool import Tool
from app.services.execution_service import handlers, resolver


class EmptyArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


async def sample_handler(arguments):
    return {"status": "ok"}


@pytest.fixture(autouse=True)
def reset_registry(monkeypatch):
    monkeypatch.setattr(handlers, "_HANDLERS", {})
    monkeypatch.setattr(resolver, "TOOL_HANDLER_MAP", {})


def make_tool(tool_type="custom"):
    return Tool(
        organization_id=None,
        name="test-tool",
        tool_type=tool_type,
        configuration={},
        created_by=None,
    )


def test_unknown_tool_type_is_rejected():
    with pytest.raises(resolver.ToolHandlerNotFoundError):
        resolver.resolve_tool_handler(make_tool("unknown"))


def test_unregistered_handler_is_rejected():
    resolver.TOOL_HANDLER_MAP["custom"] = "custom.handler"

    with pytest.raises(resolver.ToolHandlerNotFoundError):
        resolver.resolve_tool_handler(make_tool())


def test_explicit_mapping_resolves_registered_handler():
    handlers.register_handler(
        "custom.handler",
        sample_handler,
        EmptyArguments,
    )
    resolver.TOOL_HANDLER_MAP["custom"] = "custom.handler"

    registration = resolver.resolve_tool_handler(make_tool())

    assert registration.handler is sample_handler
    assert registration.argument_model is EmptyArguments


def test_invalid_tool_object_is_rejected():
    with pytest.raises(TypeError, match="Tool model instance"):
        resolver.resolve_tool_handler({"tool_type": "custom"})
