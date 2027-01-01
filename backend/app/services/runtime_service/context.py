"""Bounded conversation-context construction.

Only user-facing messages are ever placed into the model context; internal
chain-of-thought is never persisted and therefore never replayed.
"""

from collections.abc import Sequence

from app.models.conversation_message import ConversationMessage
from app.services.runtime_service.limits import RuntimeLimits

_ROLE_LABELS = {
    "user": "User",
    "assistant": "Assistant",
    "system": "System",
    "tool": "Tool",
}

_TRUNCATION_MARKER = "\n...[earlier context truncated]"


def truncate_to_bytes(text: str, max_bytes: int) -> str:
    """Truncate ``text`` to at most ``max_bytes`` UTF-8 bytes.

    The most recent content is preserved because it is the most relevant to
    the current turn.
    """

    encoded = text.encode("utf-8")

    if len(encoded) <= max_bytes:
        return text

    marker = _TRUNCATION_MARKER.encode("utf-8")
    budget = max(max_bytes - len(marker), 0)

    return (
        encoded[-budget:].decode("utf-8", "ignore") + _TRUNCATION_MARKER
    )


def build_transcript(
    messages: Sequence[ConversationMessage],
    *,
    limits: RuntimeLimits,
) -> str:
    """Render the most recent conversation messages into a bounded transcript."""

    if not messages:
        return ""

    selected = list(messages)[-limits.max_context_messages :]

    lines = []

    for message in selected:
        label = _ROLE_LABELS.get(message.role, "Message")
        content = message.content or ""
        lines.append(f"{label}: {content}")

    return truncate_to_bytes("\n".join(lines), limits.max_context_bytes)
