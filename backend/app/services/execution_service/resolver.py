from app.models.tool import Tool
from app.services.execution_service.handlers import (
    HandlerNotFoundError,
    HandlerRegistration,
    get_handler,
)

TOOL_HANDLER_MAP: dict[str, str] = {}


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
