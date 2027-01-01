"""Deterministic, opaque cursor pagination.

Cursors are base64url-encoded JSON of ``(created_at, id)`` of the last row of
a page. Listings are ordered by ``created_at DESC, id DESC`` (a total order,
since ``id`` is unique), and the next page is fetched with a strict keyset
comparison. This guarantees no duplicated or skipped rows even when many
rows share the same timestamp.
"""

import base64
import binascii
import json
from datetime import datetime
from uuid import UUID

MAX_CURSOR_LENGTH = 512


class InvalidCursorError(ValueError):
    """Raised when a cursor is malformed or otherwise unusable."""


def encode_cursor(*, created_at: datetime, id: UUID) -> str:
    """Encode the last row of a page into an opaque cursor string."""

    payload = {
        "created_at": created_at.isoformat(),
        "id": str(id),
    }

    raw = json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")

    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    """Decode and validate a cursor into ``(created_at, id)``.

    Raises ``InvalidCursorError`` for any malformed input; callers are
    expected to translate this into an HTTP 422 response.
    """

    if not isinstance(cursor, str):
        raise InvalidCursorError("Cursor must be a string.")

    if not cursor or len(cursor) > MAX_CURSOR_LENGTH:
        raise InvalidCursorError("Cursor is empty or too long.")

    padded = cursor + "=" * (-len(cursor) % 4)

    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(raw)
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise InvalidCursorError("Cursor is not valid.") from exc

    if not isinstance(payload, dict) or set(payload) != {"created_at", "id"}:
        raise InvalidCursorError("Cursor is not valid.")

    try:
        created_at = datetime.fromisoformat(payload["created_at"])
        row_id = UUID(payload["id"])
    except (ValueError, TypeError, AttributeError) as exc:
        raise InvalidCursorError("Cursor is not valid.") from exc

    if created_at.tzinfo is None:
        raise InvalidCursorError("Cursor is not valid.")

    return created_at, row_id


def trim_page(rows: list, *, limit: int) -> tuple[list, str | None]:
    """Split rows fetched with ``limit + 1`` into a page and next cursor.

    ``rows`` must be ordered by ``created_at DESC, id DESC`` and expose
    ``created_at`` and ``id`` attributes. Returns ``(page, next_cursor)``
    where ``next_cursor`` is ``None`` when the page is the last one.
    """

    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor: str | None = None

    if has_more and page:
        last = page[-1]
        next_cursor = encode_cursor(created_at=last.created_at, id=last.id)

    return page, next_cursor
