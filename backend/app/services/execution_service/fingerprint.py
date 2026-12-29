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
