"""Built-in trusted tool handlers for the agent runtime.

Importing this package registers every built-in handler in the server-side
handler registry. Registration only ever happens here, in trusted application
code; tool configuration can never introduce executable code -- it can only
reference an already-registered handler name.

``TOOL_HANDLER_MAP`` maps a tool *type* to the name of the trusted handler
that implements it. ``TOOL_HANDLER_MAP`` is the source of truth for the
execution resolver.
"""

from app.tools.calculator import HANDLER_NAME as CALCULATOR_HANDLER
from app.tools.calculator import register as register_calculator
from app.tools.datetime_tool import HANDLER_NAME as DATETIME_HANDLER
from app.tools.datetime_tool import register as register_datetime
from app.tools.http_tool import HANDLER_NAME as HTTP_HANDLER
from app.tools.http_tool import register as register_http
from app.tools.text_tool import HANDLER_NAME as TEXT_HANDLER
from app.tools.text_tool import register as register_text
from app.tools.web_search import HANDLER_NAME as WEB_SEARCH_HANDLER
from app.tools.web_search import register as register_web_search

TOOL_HANDLER_MAP: dict[str, str] = {
    "calculator": CALCULATOR_HANDLER,
    "datetime": DATETIME_HANDLER,
    "text": TEXT_HANDLER,
    "web_search": WEB_SEARCH_HANDLER,
    "http": HTTP_HANDLER,
}

# Adapter keys the platform recognises (Blueprint §8.2 ``tools.adapter_key``).
# ``BUILTIN_ADAPTER_KEYS`` have a trusted handler registered in this process;
# ``RESERVED_ADAPTER_KEYS`` are declared for the registry but carry no
# built-in handler yet -- a tool may be registered with one of them, but it
# can only be *executed* once a trusted handler is registered for the key.
BUILTIN_ADAPTER_KEYS: frozenset[str] = frozenset(TOOL_HANDLER_MAP)
RESERVED_ADAPTER_KEYS: frozenset[str] = frozenset(
    {"custom", "database", "email"}
)
TOOL_ADAPTER_KEYS: frozenset[str] = (
    BUILTIN_ADAPTER_KEYS | RESERVED_ADAPTER_KEYS
)

# The default (and, today, only) action an adapter exposes. Blueprint §8.2
# ``tools.action`` names the specific operation a tool exposes; the current
# architecture exposes a single ``execute`` operation per adapter, so the
# catalog below maps every adapter key to that operation. The mapping is
# explicit so an unsupported ``(adapter_key, action)`` pair can be rejected at
# registration time rather than at execution time.
DEFAULT_ACTION = "execute"

ADAPTER_SUPPORTED_ACTIONS: dict[str, frozenset[str]] = {
    key: frozenset({DEFAULT_ACTION}) for key in TOOL_ADAPTER_KEYS
}

_REGISTERED = False


def register_builtin_handlers() -> None:
    """Register the built-in handlers exactly once per process."""

    global _REGISTERED

    if _REGISTERED:
        return

    register_calculator()
    register_datetime()
    register_text()
    register_web_search()
    register_http()

    _REGISTERED = True


register_builtin_handlers()


__all__ = [
    "ADAPTER_SUPPORTED_ACTIONS",
    "BUILTIN_ADAPTER_KEYS",
    "DEFAULT_ACTION",
    "RESERVED_ADAPTER_KEYS",
    "TOOL_ADAPTER_KEYS",
    "TOOL_HANDLER_MAP",
    "register_builtin_handlers",
]
