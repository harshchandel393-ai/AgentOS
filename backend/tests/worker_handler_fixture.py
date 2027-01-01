"""Trusted handler registry used by subprocess worker tests.

Imported inside the worker child process via ``AGENTOS_WORKER_HANDLERS_MODULE``
so the child resolves handler names against a real, trusted registry. This
module is intentionally *not* imported by the test process itself.
"""

import asyncio

from pydantic import BaseModel, ConfigDict

from app.services.execution_service.handlers import register_handler


class EchoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str


async def echo_handler(arguments: dict) -> dict:
    return {"echo": arguments["message"]}


async def slow_handler(arguments: dict) -> dict:
    await asyncio.sleep(10)
    return {"slept": True}


async def failing_handler(arguments: dict) -> dict:
    raise RuntimeError("boom")


async def non_object_handler(arguments: dict) -> dict:
    return ["not", "an", "object"]  # type: ignore[return-value]


register_handler("fixture.echo", echo_handler, EchoArguments)
register_handler("fixture.slow", slow_handler, EchoArguments)
register_handler("fixture.failing", failing_handler, EchoArguments)
register_handler("fixture.nonobject", non_object_handler, EchoArguments)
