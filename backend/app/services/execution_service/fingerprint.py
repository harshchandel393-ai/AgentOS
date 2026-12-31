import hashlib
import json
from typing import Any
from uuid import UUID

MAX_ARGUMENT_BYTES = 65_536


def _fingerprint_payload(payload: dict[str, Any]) -> str:
    try:
        serialized = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(
            "Execution arguments must contain valid JSON data."
        ) from exc

    encoded = serialized.encode("utf-8")

    if len(encoded) > MAX_ARGUMENT_BYTES:
        raise ValueError(
            "Execution arguments exceed the maximum allowed size."
        )

    return hashlib.sha256(encoded).hexdigest()


def fingerprint_arguments(arguments: dict[str, Any]) -> str:
    if not isinstance(arguments, dict):
        raise TypeError("Execution arguments must be a dictionary.")

    return _fingerprint_payload(arguments)


def validate_handler_output(result: Any) -> dict[str, Any]:
    """Validate a trusted handler result and derive safe result metadata.

    The raw output is never returned or persisted. Only non-sensitive
    metadata describing the shape of the result is produced. Output must be a
    JSON-serializable object with finite numbers and a bounded size.
    """

    if not isinstance(result, dict):
        raise TypeError("Handler output must be a JSON object.")

    # Reuses the JSON safety checks: rejects non-finite numbers, unsupported
    # object types and oversized payloads.
    _fingerprint_payload(result)

    return {
        "result_type": "object",
        "result_field_count": len(result),
    }


def fingerprint_execution_request(
    *,
    organization_id: UUID,
    agent_id: UUID,
    tool_id: UUID,
    action: str,
    resource: str,
    arguments: dict[str, Any],
) -> str:
    if not isinstance(arguments, dict):
        raise TypeError("Execution arguments must be a dictionary.")

    payload = {
        "organization_id": str(organization_id),
        "agent_id": str(agent_id),
        "tool_id": str(tool_id),
        "action": action,
        "resource": resource,
        "arguments": arguments,
    }

    return _fingerprint_payload(payload)
