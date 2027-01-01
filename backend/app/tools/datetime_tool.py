"""A date/time utility tool.

Supports ``now``, ``parse``, ``add`` and ``diff`` operations over ISO-8601
timestamps. Timezone names are validated against the IANA database, and every
offset is bounded so the tool cannot be used for unbounded computation.
"""

from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field

from app.services.execution_service.handlers import register_handler
from app.tools.errors import ToolInputError

HANDLER_NAME = "datetime"

MAX_TIMESTAMP_LENGTH = 64
MAX_TIMEZONE_LENGTH = 64

# Bounds: +/- 100000 units of up to a week is roughly two thousand years;
# the guard below rejects anything beyond a decade in seconds.
MAX_AMOUNT = 100_000
MAX_OFFSET_SECONDS = 10 * 365 * 24 * 3_600

TimeUnit = Literal["seconds", "minutes", "hours", "days", "weeks"]

_UNIT_SECONDS: dict[str, int] = {
    "seconds": 1,
    "minutes": 60,
    "hours": 3_600,
    "days": 86_400,
    "weeks": 604_800,
}


class DateTimeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    operation: Literal["now", "parse", "add", "diff"] = "now"
    timestamp: str | None = Field(
        default=None,
        max_length=MAX_TIMESTAMP_LENGTH,
    )
    other_timestamp: str | None = Field(
        default=None,
        max_length=MAX_TIMESTAMP_LENGTH,
    )
    timezone: str | None = Field(
        default=None,
        max_length=MAX_TIMEZONE_LENGTH,
    )
    amount: float | None = Field(
        default=None,
        ge=-MAX_AMOUNT,
        le=MAX_AMOUNT,
    )
    unit: TimeUnit | None = None


class DateTimeOutput(BaseModel):
    operation: str
    iso: str | None = None
    utc: str | None = None
    epoch_seconds: float | None = None
    date: str | None = None
    seconds: float | None = None
    first: str | None = None
    second: str | None = None


def _parse_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ToolInputError(
            "The timestamp is not a valid ISO-8601 value."
        ) from exc

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)

    return parsed


def _resolve_zone(name: str | None) -> ZoneInfo | None:
    if name is None:
        return None

    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ToolInputError("The timezone is not recognized.") from exc


def _describe(operation: str, moment: datetime) -> DateTimeOutput:
    return DateTimeOutput(
        operation=operation,
        iso=moment.isoformat(),
        utc=moment.astimezone(UTC).isoformat(),
        epoch_seconds=moment.timestamp(),
        date=moment.date().isoformat(),
    )


async def datetime_handler(arguments: dict) -> dict:
    payload = DateTimeInput.model_validate(arguments)
    zone = _resolve_zone(payload.timezone)

    if payload.operation == "now":
        return _describe(
            "now",
            datetime.now(zone or UTC),
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "parse":
        if not payload.timestamp:
            raise ToolInputError("A timestamp is required for 'parse'.")

        return _describe(
            "parse",
            _parse_timestamp(payload.timestamp),
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "add":
        if payload.amount is None or payload.unit is None:
            raise ToolInputError(
                "'amount' and 'unit' are required for 'add'."
            )

        offset_seconds = payload.amount * _UNIT_SECONDS[payload.unit]

        if abs(offset_seconds) > MAX_OFFSET_SECONDS:
            raise ToolInputError("The offset is out of range.")

        base = (
            _parse_timestamp(payload.timestamp)
            if payload.timestamp
            else datetime.now(UTC)
        )

        return _describe(
            "add",
            base + timedelta(seconds=offset_seconds),
        ).model_dump(mode="json", exclude_none=True)

    if not payload.timestamp or not payload.other_timestamp:
        raise ToolInputError("Two timestamps are required for 'diff'.")

    first = _parse_timestamp(payload.timestamp)
    second = _parse_timestamp(payload.other_timestamp)

    return DateTimeOutput(
        operation="diff",
        seconds=(second - first).total_seconds(),
        first=first.astimezone(UTC).isoformat(),
        second=second.astimezone(UTC).isoformat(),
    ).model_dump(mode="json", exclude_none=True)


def register() -> None:
    register_handler(HANDLER_NAME, datetime_handler, DateTimeInput)
