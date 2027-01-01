"""Web search tool backed by an operator-configured HTTPS endpoint.

The tool is disabled until an endpoint and (optionally) a credential are
configured through the environment. The credential is read from settings only,
sent as a bearer header and never returned or logged. Live verification
requires real provider credentials.
"""

from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import settings
from app.services.execution_service.handlers import register_handler
from app.tools.errors import ToolConfigurationError, ToolRequestError

HANDLER_NAME = "web_search"

MAX_QUERY_LENGTH = 400
MAX_RESULTS_CEILING = 20
MAX_TITLE_LENGTH = 300
MAX_URL_LENGTH = 2_000
MAX_SNIPPET_LENGTH = 500

_RESULT_LIST_KEYS = ("results", "items", "data", "hits", "documents")


class WebSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH)
    max_results: int = Field(default=5, ge=1, le=MAX_RESULTS_CEILING)


class WebSearchResult(BaseModel):
    title: str
    url: str
    snippet: str


class WebSearchOutput(BaseModel):
    query: str
    count: int
    results: list[WebSearchResult]


def _result_items(data: Any) -> list[Any]:
    if isinstance(data, dict):
        for key in _RESULT_LIST_KEYS:
            value = data.get(key)

            if isinstance(value, list):
                return value

        return []

    if isinstance(data, list):
        return data

    return []


def _normalize_item(item: Any) -> WebSearchResult:
    if not isinstance(item, dict):
        return WebSearchResult(
            title="",
            url="",
            snippet=str(item)[:MAX_SNIPPET_LENGTH],
        )

    url = item.get("url") or item.get("link") or ""

    return WebSearchResult(
        title=str(item.get("title") or item.get("name") or "")[:MAX_TITLE_LENGTH],
        url=str(url)[:MAX_URL_LENGTH],
        snippet=str(
            item.get("snippet")
            or item.get("description")
            or item.get("text")
            or ""
        )[:MAX_SNIPPET_LENGTH],
    )


async def web_search_handler(arguments: dict) -> dict:
    payload = WebSearchInput.model_validate(arguments)

    if not settings.WEB_SEARCH_ENABLED:
        raise ToolConfigurationError(
            "Web search is not enabled for this deployment."
        )

    endpoint = (settings.WEB_SEARCH_ENDPOINT or "").strip()

    if not endpoint.startswith("https://"):
        raise ToolConfigurationError(
            "The web search endpoint must be an HTTPS URL."
        )

    max_results = min(
        payload.max_results,
        settings.WEB_SEARCH_MAX_RESULTS,
        MAX_RESULTS_CEILING,
    )

    headers = {"Accept": "application/json"}

    if settings.WEB_SEARCH_API_KEY:
        headers["Authorization"] = f"Bearer {settings.WEB_SEARCH_API_KEY}"

    try:
        async with httpx.AsyncClient(
            timeout=settings.WEB_SEARCH_TIMEOUT_SECONDS,
        ) as client:
            response = await client.get(
                endpoint,
                params={"q": payload.query, "count": max_results},
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolRequestError("The web search request failed.") from exc

    results = [
        _normalize_item(item) for item in _result_items(data)
    ][:max_results]

    return WebSearchOutput(
        query=payload.query,
        count=len(results),
        results=results,
    ).model_dump(mode="json")


def register() -> None:
    register_handler(HANDLER_NAME, web_search_handler, WebSearchInput)
