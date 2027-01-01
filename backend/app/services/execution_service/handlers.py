import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


class HandlerError(Exception):
    """Base exception for tool handler errors."""


class HandlerNotFoundError(HandlerError):
    """Raised when a tool has no explicitly registered handler."""


@dataclass(frozen=True)
class HandlerRegistration:
    handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
    argument_model: type[BaseModel]
    name: str = ""


_HANDLERS: dict[str, HandlerRegistration] = {}


def register_handler(
    name: str,
    handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    argument_model: type[BaseModel],
) -> None:
    """Register a trusted, server-side asynchronous tool handler.

    Only explicitly registered coroutine callables are accepted. Tool
    configuration can never introduce executable code; it can only reference
    a handler name that must already exist here.
    """

    if not isinstance(name, str):
        raise TypeError("Handler name must be a string")

    normalized_name = name.strip()

    if not normalized_name:
        raise ValueError("Handler name must not be blank")

    if not callable(handler):
        raise TypeError("handler must be an asynchronous callable")

    is_async = inspect.iscoroutinefunction(
        handler
    ) or inspect.iscoroutinefunction(type(handler).__call__)

    if not is_async:
        raise TypeError(
            "handler must be an asynchronous coroutine function"
        )

    if not isinstance(argument_model, type) or not issubclass(
        argument_model, BaseModel
    ):
        raise TypeError("argument_model must be a Pydantic BaseModel class")

    if argument_model.model_config.get("extra") != "forbid":
        raise ValueError(
            "Handler argument models must configure extra='forbid'"
        )

    if normalized_name in _HANDLERS:
        raise ValueError(f"Handler already registered: {normalized_name}")

    _HANDLERS[normalized_name] = HandlerRegistration(
        handler=handler,
        argument_model=argument_model,
        name=normalized_name,
    )


def get_handler(name: str) -> HandlerRegistration:
    registration = _HANDLERS.get(name.strip())

    if registration is None:
        raise HandlerNotFoundError(f"No handler registered for: {name}")

    return registration


def validate_handler_arguments(
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    registration = get_handler(name)
    validated = registration.argument_model.model_validate(arguments)

    return validated.model_dump(mode="python")


def registered_handlers() -> tuple[str, ...]:
    return tuple(sorted(_HANDLERS))
