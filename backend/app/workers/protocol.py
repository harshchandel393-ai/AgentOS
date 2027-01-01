"""Wire protocol for the out-of-process tool handler worker.

The transport is deliberately explicit and boring: a single JSON document is
sent to the worker on stdin and exactly one JSON document is returned on
stdout. Only *handler names* and JSON arguments cross the boundary - never
code. The worker resolves the handler name against its own trusted registry,
so a malicious payload cannot introduce executable behaviour.

Nothing here is a security boundary on its own; see
``app/workers/dispatcher.py`` and the README for the isolation caveats.
"""

import json
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = 1

# stdout sentinel so that incidental prints from a handler cannot be confused
# with the structured result.
RESULT_SENTINEL = "__AGENTOS_WORKER_RESULT__"

DEFAULT_MAX_TASK_BYTES = 262_144
DEFAULT_MAX_RESULT_BYTES = 262_144


class WorkerProtocolError(Exception):
    """Raised when a task or result document is malformed."""


@dataclass(frozen=True)
class WorkerTask:
    handler_name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class WorkerResult:
    ok: bool
    result: dict[str, Any] | None = None

    error_code: str | None = None
    error_message: str | None = None


def encode_task(
    *,
    handler_name: str,
    arguments: dict[str, Any],

) -> str:
    """Serialize a task request into a single JSON line."""

    if not isinstance(handler_name, str) or not handler_name.strip():
        raise WorkerProtocolError("handler_name must be a non-empty string.")

    if not isinstance(arguments, dict):
        raise WorkerProtocolError("arguments must be a JSON object.")

    document = {
        "version": PROTOCOL_VERSION,
        "handler_name": handler_name,
        "arguments": arguments,
    }

    return json.dumps(
        document,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def decode_task(raw: str, *, max_bytes: int) -> WorkerTask:
    """Parse and validate a task request."""

    if not isinstance(raw, str):
        raise WorkerProtocolError("Task payload must be text.")

    if len(raw.encode("utf-8")) > max_bytes:
        raise WorkerProtocolError("Task payload exceeds the size limit.")

    try:
        document = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise WorkerProtocolError("Task payload is not valid JSON.") from exc

    if not isinstance(document, dict):
        raise WorkerProtocolError("Task payload must be a JSON object.")

    if document.get("version") != PROTOCOL_VERSION:
        raise WorkerProtocolError("Unsupported worker protocol version.")

    handler_name = document.get("handler_name")
    arguments = document.get("arguments")

    if not isinstance(handler_name, str) or not handler_name.strip():
        raise WorkerProtocolError("handler_name must be a non-empty string.")

    if not isinstance(arguments, dict):
        raise WorkerProtocolError("arguments must be a JSON object.")

    return WorkerTask(handler_name=handler_name, arguments=arguments)


def encode_result(result: WorkerResult) -> str:
    """Serialize a task result into a single sentinel-prefixed JSON line."""

    document = {
        "version": PROTOCOL_VERSION,
        "ok": bool(result.ok),
        "result": result.result,
        "error_code": result.error_code,
        "error_message": result.error_message,
    }

    payload = json.dumps(
        document,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )

    return f"{RESULT_SENTINEL}{payload}"


def decode_result(raw: str, *, max_bytes: int) -> WorkerResult:
    """Parse the worker's structured result line."""

    if len(raw.encode("utf-8")) > max_bytes:
        raise WorkerProtocolError("Result payload exceeds the size limit.")

    try:
        document = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise WorkerProtocolError("Result payload is not valid JSON.") from exc

    if not isinstance(document, dict):
        raise WorkerProtocolError("Result payload must be a JSON object.")

    if document.get("version") != PROTOCOL_VERSION:
        raise WorkerProtocolError("Unsupported worker protocol version.")

    ok = document.get("ok")
    result = document.get("result")
    error_code = document.get("error_code")
    error_message = document.get("error_message")

    if not isinstance(ok, bool):
        raise WorkerProtocolError("Result 'ok' flag must be a boolean.")

    if ok:
        if not isinstance(result, dict):
            raise WorkerProtocolError(
                "Successful results must be a JSON object."
            )
        return WorkerResult(ok=True, result=result)

    if error_code is not None and not isinstance(error_code, str):
        raise WorkerProtocolError("error_code must be a string.")

    if error_message is not None and not isinstance(error_message, str):
        raise WorkerProtocolError("error_message must be a string.")

    return WorkerResult(
        ok=False,
        error_code=error_code or "handler_error",
        error_message=error_message or "The worker handler failed.",
    )
