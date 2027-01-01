"""Worker process entrypoint for isolated trusted-handler execution.

Run as ``python -m app.workers.bootstrap``. The process:

1. Optionally imports the module named in ``AGENTOS_WORKER_HANDLERS_MODULE``
   so the trusted handler registry is populated (handlers are registered by
   import side effects, exactly as in the API process).
2. Reads a single JSON task document from stdin.
3. Resolves the requested handler name against the *registered* registry.
   Unknown names are rejected - no code from the payload is ever executed.
4. Runs the handler and writes one sentinel-prefixed JSON result line to
   stdout.

The child never connects to the database and holds no credentials. It only
receives a handler name plus validated JSON arguments.
"""

import asyncio
import importlib
import os
import sys
from typing import Any

from app.services.execution_service.handlers import (
    HandlerNotFoundError,
    get_handler,
)
from app.workers.protocol import (
    DEFAULT_MAX_TASK_BYTES,
    WorkerProtocolError,
    WorkerResult,
    decode_task,
    encode_result,
)

_MAX_TASK_BYTES = DEFAULT_MAX_TASK_BYTES


def _load_handlers_module() -> None:
    module_name = os.environ.get("AGENTOS_WORKER_HANDLERS_MODULE", "").strip()

    if not module_name:
        return

    importlib.import_module(module_name)


async def _run_task(raw_task: str) -> WorkerResult:
    try:
        task = decode_task(raw_task, max_bytes=_MAX_TASK_BYTES)
    except WorkerProtocolError as exc:
        return WorkerResult(
            ok=False,
            error_code="invalid_task",
            error_message=str(exc),
        )

    try:
        registration = get_handler(task.handler_name)
    except HandlerNotFoundError:
        return WorkerResult(
            ok=False,
            error_code="handler_not_registered",
            error_message="No trusted handler is registered for this name.",
        )

    try:
        result: dict[str, Any] = await registration.handler(task.arguments)
    except Exception:  # noqa: BLE001
        return WorkerResult(
            ok=False,
            error_code="handler_execution_failed",
            error_message="The trusted tool handler failed.",
        )

    if not isinstance(result, dict):
        return WorkerResult(
            ok=False,
            error_code="invalid_handler_output",
            error_message="Handler output must be a JSON object.",
        )

    return WorkerResult(ok=True, result=result)


def main() -> int:
    raw_task = sys.stdin.read()

    try:
        _load_handlers_module()
    except Exception:  # noqa: BLE001
        # Never leak import errors to stdout; report a protocol error instead.
        sys.stdout.write(
            encode_result(
                WorkerResult(
                    ok=False,
                    error_code="bootstrap_failed",
                    error_message="The worker could not load its handlers.",
                )
            )
            + "\n"
        )
        return 1

    try:
        result = asyncio.run(_run_task(raw_task))
    except Exception:  # noqa: BLE001
        result = WorkerResult(
            ok=False,
            error_code="worker_crashed",
            error_message="The worker process crashed.",
        )

    sys.stdout.write(encode_result(result) + "\n")
    sys.stdout.flush()
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
