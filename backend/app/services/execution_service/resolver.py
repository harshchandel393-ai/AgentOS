from app.models.tool import Tool
from app.services.execution_service.handlers import (
    HandlerNotFoundError,
    HandlerRegistration,
    get_handler,
)
from app.tools import TOOL_HANDLER_MAP as _BUILTIN_TOOL_HANDLER_MAP

# Tool type -> trusted handler name. Populated from the built-in tool package
# so importing the resolver also registers the built-in handlers. Tests
# monkeypatch this attribute to isolate the registry.
TOOL_HANDLER_MAP: dict[str, str] = dict(_BUILTIN_TOOL_HANDLER_MAP)


class ToolHandlerNotFoundError(Exception):
    """Raised when a tool has no trusted handler mapping."""


def resolve_tool_handler(tool: Tool) -> HandlerRegistration:
    if not isinstance(tool, Tool):
        raise TypeError("A Tool model instance is required.")

    handler_name = TOOL_HANDLER_MAP.get(tool.tool_type)

    if handler_name is None:
        raise ToolHandlerNotFoundError(
            "No trusted handler mapping exists for this tool type."
        )

    try:
        return get_handler(handler_name)
    except HandlerNotFoundError as exc:
        raise ToolHandlerNotFoundError(
            "The configured server-side handler is not registered."
        ) from exc
