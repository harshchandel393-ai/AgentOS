import base64
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.pagination import (
    InvalidCursorError,
    decode_cursor,
    encode_cursor,
    trim_page,
)


class _Row:
    def __init__(self, created_at, row_id):
        self.created_at = created_at
        self.id = row_id


def _encode_raw(payload: dict) -> str:
    raw = json.dumps(payload).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def test_encode_decode_round_trip():
    created_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    row_id = uuid4()

    cursor = encode_cursor(created_at=created_at, id=row_id)
    decoded_at, decoded_id = decode_cursor(cursor)

    assert decoded_at == created_at
    assert decoded_id == row_id


def test_cursor_is_url_safe():
    cursor = encode_cursor(created_at=datetime.now(UTC), id=uuid4())

    assert all(char.isalnum() or char in "-_" for char in cursor)


def test_decode_cursor_is_deterministic():
    created_at = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
    row_id = uuid4()

    assert encode_cursor(created_at=created_at, id=row_id) == encode_cursor(
        created_at=created_at, id=row_id
    )


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not base64!!",
        "!!!",
        _encode_raw({}),
        _encode_raw({"created_at": "2026-01-01T00:00:00+00:00"}),
        _encode_raw(
            {
                "created_at": "2026-01-01T00:00:00+00:00",
                "id": str(uuid4()),
                "extra": 1,
            }
        ),
    ],
)
def test_decode_cursor_rejects_malformed(cursor):
    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor)


def test_decode_cursor_rejects_naive_datetime():
    cursor = _encode_raw(
        {"created_at": "2026-01-01T00:00:00", "id": str(uuid4())}
    )

    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor)


def test_decode_cursor_rejects_overlong_input():
    with pytest.raises(InvalidCursorError):
        decode_cursor("a" * 4096)


def test_decode_cursor_rejects_non_string():
    with pytest.raises(InvalidCursorError):
        decode_cursor(None)


def test_trim_page_returns_full_page_without_next_cursor():
    rows = [_Row(datetime.now(UTC), uuid4()) for _ in range(3)]

    page, next_cursor = trim_page(rows, limit=5)

    assert page == rows
    assert next_cursor is None


def test_trim_page_truncates_and_emits_next_cursor():
    now = datetime.now(UTC)
    rows = [_Row(now - timedelta(seconds=index), uuid4()) for index in range(4)]

    page, next_cursor = trim_page(rows, limit=3)

    assert page == rows[:3]
    assert next_cursor is not None

    decoded_at, decoded_id = decode_cursor(next_cursor)
    assert decoded_at == rows[2].created_at
    assert decoded_id == rows[2].id


def test_trim_page_handles_empty_rows():
    page, next_cursor = trim_page([], limit=3)

    assert page == []
    assert next_cursor is None
