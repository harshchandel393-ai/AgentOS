"""A safe outbound HTTP/API request tool with SSRF protections.

Every request is constrained by:

* a scheme allowlist (``https`` by default);
* rejection of credentials embedded in the URL;
* DNS resolution followed by blocking of loopback, private, link-local,
  reserved, multicast and unspecified addresses (including IPv4-mapped IPv6)
  unless private networks are explicitly enabled by configuration;
* manual, re-validated redirect following with a hard redirect limit;
* a bounded wall-clock timeout and a bounded response body size.

Known limitation: the destination address is validated immediately before the
request, but the HTTP client performs its own DNS lookup. A hostile DNS server
could therefore still rebind between validation and connection. Full protection
requires pinning the resolved address, which is not implemented here.
"""

import asyncio
import ipaddress
import socket
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import settings
from app.services.execution_service.handlers import register_handler
from app.tools.errors import ToolInputError, ToolRequestError

HANDLER_NAME = "http"

MAX_URL_LENGTH = 2_000
MAX_HEADER_COUNT = 20
MAX_HEADER_VALUE_LENGTH = 1_000
MAX_REQUEST_BODY_LENGTH = 16_384
MAX_SAFE_RESPONSE_BYTES = 16_384
MAX_RESPONSE_HEADER_COUNT = 20
MAX_RESPONSE_HEADER_VALUE_LENGTH = 500
MAX_TIMEOUT_SECONDS = 30.0
MAX_REDIRECTS_CEILING = 5
_ALLOWED_SCHEME_NAMES = frozenset({"http", "https"})
_FORBIDDEN_REQUEST_HEADERS = frozenset(
    {"host", "content-length", "transfer-encoding", "connection"}
)
_SENSITIVE_RESPONSE_HEADERS = frozenset(
    {"set-cookie", "set-cookie2", "www-authenticate", "proxy-authenticate"}
)


class HttpRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=MAX_URL_LENGTH)
    method: Literal[
        "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"
    ] = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    query: dict[str, str] = Field(default_factory=dict)
    json_body: Any = None
    body: str | None = Field(default=None, max_length=MAX_REQUEST_BODY_LENGTH)

    @field_validator("headers")
    @classmethod
    def _validate_headers(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_HEADER_COUNT:
            raise ValueError("Too many request headers.")

        for name, item in value.items():
            if name.strip().lower() in _FORBIDDEN_REQUEST_HEADERS:
                raise ValueError("That request header is not allowed.")

            if any(char in name or char in item for char in ("\r", "\n")):
                raise ValueError("Header values must not contain newlines.")

            if len(item) > MAX_HEADER_VALUE_LENGTH:
                raise ValueError("A request header value is too long.")

        return value

    @field_validator("query")
    @classmethod
    def _validate_query(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_HEADER_COUNT:
            raise ValueError("Too many query parameters.")

        return value


class HttpResponseOutput(BaseModel):
    url: str
    status_code: int
    content_type: str
    headers: dict[str, str]
    body: str
    truncated: bool
    elapsed_ms: int


def _allowed_schemes() -> frozenset[str]:
    raw = settings.HTTP_TOOL_ALLOWED_SCHEMES or ""
    schemes = {
        part.strip().lower() for part in raw.split(",") if part.strip()
    }
    allowed = schemes & _ALLOWED_SCHEME_NAMES

    return frozenset(allowed) if allowed else frozenset({"https"})


def _is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped

        if mapped is not None:
            address = mapped

    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


async def _resolve_addresses(
    host: str,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror as exc:
        raise ToolRequestError("The destination host could not be resolved.") from exc

    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []

    for info in infos:
        raw_address = info[4][0]

        try:
            addresses.append(ipaddress.ip_address(raw_address))
        except ValueError:
            continue

    if not addresses:
        raise ToolRequestError("The destination host could not be resolved.")

    return addresses


async def _validate_url(url: str) -> None:
    parsed = urlparse(url)

    if parsed.scheme.lower() not in _allowed_schemes():
        raise ToolInputError("The URL scheme is not allowed.")

    if not parsed.hostname:
        raise ToolInputError("The URL must include a host.")

    if parsed.username or parsed.password:
        raise ToolInputError("Credentials in URLs are not allowed.")

    if settings.HTTP_TOOL_ALLOW_PRIVATE_NETWORKS:
        return

    for address in await _resolve_addresses(parsed.hostname):
        if _is_blocked_address(address):
            raise ToolInputError(
                "The destination address is not permitted."
            )


def _effective_body_limit() -> int:
    return max(
        1_024,
        min(settings.HTTP_TOOL_MAX_RESPONSE_BYTES, MAX_SAFE_RESPONSE_BYTES),
    )


def _effective_timeout() -> float:
    return max(
        1.0,
        min(settings.HTTP_TOOL_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS),
    )


def _effective_redirects() -> int:
    return max(0, min(settings.HTTP_TOOL_MAX_REDIRECTS, MAX_REDIRECTS_CEILING))


def _safe_response_headers(response: httpx.Response) -> dict[str, str]:
    safe: dict[str, str] = {}

    for name, value in list(response.headers.items())[:MAX_RESPONSE_HEADER_COUNT]:
        lowered = name.lower()

        if lowered in _SENSITIVE_RESPONSE_HEADERS:
            continue

        safe[lowered] = value[:MAX_RESPONSE_HEADER_VALUE_LENGTH]

    return safe


def _snapshot(
    response: httpx.Response,
    content: bytes,
    truncated: bool,
) -> HttpResponseOutput:
    return HttpResponseOutput(
        url=str(response.url),
        status_code=response.status_code,
        content_type=response.headers.get("content-type", "")[:200],
        headers=_safe_response_headers(response),
        body=content.decode("utf-8", errors="replace"),
        truncated=truncated,
        elapsed_ms=int(response.elapsed.total_seconds() * 1_000),
    )


async def _read_bounded(
    response: httpx.Response,
    limit: int,
) -> tuple[bytes, bool]:
    buffer = bytearray()
    truncated = False

    async for chunk in response.aiter_bytes():
        if len(buffer) + len(chunk) > limit:
            remaining = limit - len(buffer)

            if remaining > 0:
                buffer.extend(chunk[:remaining])

            truncated = True
            break

        buffer.extend(chunk)

    return bytes(buffer), truncated


async def _perform_request(payload: HttpRequestInput) -> HttpResponseOutput:
    limit = _effective_body_limit()
    max_redirects = _effective_redirects()
    url = payload.url
    method = payload.method

    kwargs: dict[str, Any] = {}

    if payload.headers:
        kwargs["headers"] = payload.headers

    if payload.query:
        kwargs["params"] = payload.query

    if method not in {"GET", "HEAD"}:
        if payload.json_body is not None:
            kwargs["json"] = payload.json_body
        elif payload.body is not None:
            kwargs["content"] = payload.body

    async with httpx.AsyncClient(
        timeout=_effective_timeout(),
        follow_redirects=False,
    ) as client:
        for _ in range(max_redirects + 1):
            await _validate_url(url)

            async with client.stream(method, url, **kwargs) as response:
                if response.is_redirect:
                    location = response.headers.get("location")

                    if not location:
                        return _snapshot(response, b"", False)

                    url = urljoin(str(response.url), location)

                    if method not in {"GET", "HEAD"}:
                        method = "GET"
                        kwargs.pop("json", None)
                        kwargs.pop("content", None)

                    continue

                content, truncated = await _read_bounded(response, limit)
                return _snapshot(response, content, truncated)

    raise ToolRequestError("The request exceeded the redirect limit.")


async def http_handler(arguments: dict) -> dict:
    payload = HttpRequestInput.model_validate(arguments)

    try:
        result = await _perform_request(payload)
    except ToolInputError:
        raise
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise ToolRequestError("The outbound HTTP request failed.") from exc

    return result.model_dump(mode="json")


def register() -> None:
    register_handler(HANDLER_NAME, http_handler, HttpRequestInput)
