"""Structured text processing tool.

Deliberately offers no user-supplied regular expressions: every operation is
implemented with fixed, trusted patterns so the model can never trigger
catastrophic backtracking (ReDoS) or reach arbitrary computation.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.execution_service.handlers import register_handler
from app.tools.errors import ToolInputError

HANDLER_NAME = "text"

MAX_TEXT_LENGTH = 20_000
MAX_ITEMS = 100
DEFAULT_ITEM_LIMIT = 25

TextOperation = Literal[
    "word_count",
    "normalize_whitespace",
    "transform_case",
    "truncate",
    "split_lines",
    "unique_lines",
    "extract_emails",
    "extract_urls",
]

_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_PATTERN = re.compile(r"https?://[^\s<>\"')]+")
_WHITESPACE_PATTERN = re.compile(r"\s+")


class TextInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: TextOperation
    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)
    case: Literal["lower", "upper", "title"] | None = None
    max_length: int | None = Field(
        default=None,
        ge=1,
        le=MAX_TEXT_LENGTH,
    )
    limit: int | None = Field(default=None, ge=1, le=MAX_ITEMS)


class TextOutput(BaseModel):
    operation: str
    result: str | None = None
    word_count: int | None = None
    character_count: int | None = None
    line_count: int | None = None
    items: list[str] | None = None
    count: int | None = None
    truncated: bool | None = None


def _item_limit(payload: TextInput) -> int:
    return payload.limit or DEFAULT_ITEM_LIMIT


async def text_handler(arguments: dict) -> dict:
    payload = TextInput.model_validate(arguments)
    text = payload.text

    if payload.operation == "word_count":
        return TextOutput(
            operation=payload.operation,
            word_count=len(text.split()),
            character_count=len(text),
            line_count=len(text.splitlines()),
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "normalize_whitespace":
        return TextOutput(
            operation=payload.operation,
            result=_WHITESPACE_PATTERN.sub(" ", text).strip(),
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "transform_case":
        if payload.case is None:
            raise ToolInputError("'case' is required for 'transform_case'.")

        transformed = {
            "lower": text.lower,
            "upper": text.upper,
            "title": text.title,
        }[payload.case]()

        return TextOutput(
            operation=payload.operation,
            result=transformed,
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "truncate":
        if payload.max_length is None:
            raise ToolInputError("'max_length' is required for 'truncate'.")

        return TextOutput(
            operation=payload.operation,
            result=text[: payload.max_length],
            truncated=len(text) > payload.max_length,
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "split_lines":
        limit = _item_limit(payload)
        lines = text.splitlines()
        kept = [line for line in lines if line.strip()][:limit]

        return TextOutput(
            operation=payload.operation,
            items=kept,
            count=len(lines),
            truncated=len(lines) > len(kept),
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "unique_lines":
        limit = _item_limit(payload)
        seen: list[str] = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and stripped not in seen:
                seen.append(stripped)

        return TextOutput(
            operation=payload.operation,
            items=seen[:limit],
            count=len(seen),
            truncated=len(seen) > limit,
        ).model_dump(mode="json", exclude_none=True)

    if payload.operation == "extract_emails":
        matches = _EMAIL_PATTERN.findall(text)

    else:
        matches = _URL_PATTERN.findall(text)

    limit = _item_limit(payload)
    unique = sorted(set(matches))

    return TextOutput(
        operation=payload.operation,
        items=unique[:limit],
        count=len(unique),
        truncated=len(unique) > limit,
    ).model_dump(mode="json", exclude_none=True)


def register() -> None:
    register_handler(HANDLER_NAME, text_handler, TextInput)
