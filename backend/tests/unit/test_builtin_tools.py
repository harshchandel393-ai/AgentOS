"""Unit tests for the five built-in trusted tool handlers.

Handlers are invoked directly so the tests do not depend on the process-wide
handler registry. Where an outbound client is required it is replaced with a
deterministic fake, so no test performs real network I/O.
"""

import datetime as dt
import ipaddress
import math
from typing import ClassVar

import httpx
import pytest
from pydantic import ValidationError

from app.tools import (
    TOOL_HANDLER_MAP,
    datetime_tool,
    http_tool,
    text_tool,
    web_search,
)
from app.tools import calculator as calculator_tool
from app.tools.errors import (
    ToolConfigurationError,
    ToolInputError,
    ToolRequestError,
)


@pytest.fixture(autouse=True)
def allow_all_schemes(monkeypatch):
    """Permit http/https by default so scheme tests can be explicit."""

    from app.core.config import settings

    monkeypatch.setattr(settings, "HTTP_TOOL_ALLOWED_SCHEMES", "https,http")
    monkeypatch.setattr(settings, "HTTP_TOOL_ALLOW_PRIVATE_NETWORKS", False)


# ---------------------------------------------------------------------------
# Registration surface
# ---------------------------------------------------------------------------


def test_builtin_handler_map_covers_all_tools():
    assert TOOL_HANDLER_MAP == {
        "calculator": "calculator",
        "datetime": "datetime",
        "text": "text",
        "web_search": "web_search",
        "http": "http",
    }


def test_builtin_handlers_are_registered():
    from app.services.execution_service.handlers import registered_handlers

    names = set(registered_handlers())

    assert {
        "calculator",
        "datetime",
        "text",
        "web_search",
        "http",
    } <= names


# ---------------------------------------------------------------------------
# Calculator
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 3 * 4", 14.0),
        ("(2 + 3) * 4", 20.0),
        ("2 ** 10", 1024.0),
        ("10 / 4", 2.5),
        ("9 // 2", 4.0),
        ("9 % 4", 1.0),
        ("-3 + 1", -2.0),
        ("+5", 5.0),
    ],
)
def test_calculator_evaluates_arithmetic(expression, expected):
    assert calculator_tool.evaluate_expression(expression) == expected


def test_calculator_supports_pi_constant():
    assert calculator_tool.evaluate_expression("pi") == pytest.approx(math.pi)


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('ls')",
        "a",
        "'text'",
        "True",
        "1/0",
        "0.0/0.0",
        "2 ** 99999",
        "1 +",
        "open('/etc/passwd')",
        "lambda: 1",
        "[1, 2, 3]",
    ],
)
def test_calculator_rejects_unsafe_expressions(expression):
    with pytest.raises(ToolInputError):
        calculator_tool.evaluate_expression(expression)


@pytest.mark.asyncio
async def test_calculator_handler_returns_structured_output():
    result = await calculator_tool.calculator_handler({"expression": "6 * 7"})

    assert result == {"expression": "6 * 7", "result": 42.0}


@pytest.mark.asyncio
async def test_calculator_handler_rejects_extra_fields():
    with pytest.raises(ValidationError):
        await calculator_tool.calculator_handler(
            {"expression": "1 + 1", "unexpected": True}
        )


# ---------------------------------------------------------------------------
# Date/time
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_datetime_now_returns_iso_and_epoch():
    result = await datetime_tool.datetime_handler({"operation": "now"})

    assert result["operation"] == "now"
    assert result["date"]
    assert isinstance(result["epoch_seconds"], float)


@pytest.mark.asyncio
async def test_datetime_parse_iso_timestamp():
    result = await datetime_tool.datetime_handler(
        {"operation": "parse", "timestamp": "2020-01-02T03:04:05Z"}
    )

    assert result["iso"].startswith("2020-01-02T03:04:05")


@pytest.mark.asyncio
async def test_datetime_add_offsets_a_timestamp():
    result = await datetime_tool.datetime_handler(
        {
            "operation": "add",
            "timestamp": "2020-01-01T00:00:00Z",
            "amount": 1,
            "unit": "days",
        }
    )

    assert result["iso"].startswith("2020-01-02T00:00:00")


@pytest.mark.asyncio
async def test_datetime_diff_returns_seconds():
    result = await datetime_tool.datetime_handler(
        {
            "operation": "diff",
            "timestamp": "2020-01-01T00:00:00Z",
            "other_timestamp": "2020-01-01T00:01:00Z",
        }
    )

    assert result["seconds"] == 60.0


@pytest.mark.parametrize(
    "arguments",
    [
        {"operation": "parse"},
        {"operation": "parse", "timestamp": "not-a-date"},
        {
            "operation": "parse",
            "timestamp": "2020-01-01T00:00:00Z",
            "timezone": "Mars/Olympus",
        },
        {"operation": "add", "amount": 1},
        {"operation": "add", "unit": "days"},
        {"operation": "add", "amount": 100000, "unit": "weeks"},
        {"operation": "diff", "timestamp": "2020-01-01T00:00:00Z"},
    ],
)
@pytest.mark.asyncio
async def test_datetime_rejects_invalid_requests(arguments):
    with pytest.raises((ToolInputError, ValidationError)):
        await datetime_tool.datetime_handler(arguments)


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_text_word_count():
    result = await text_tool.text_handler(
        {"operation": "word_count", "text": "one two three"}
    )

    assert result["word_count"] == 3
    assert result["character_count"] == 13


@pytest.mark.asyncio
async def test_text_normalize_whitespace():
    result = await text_tool.text_handler(
        {"operation": "normalize_whitespace", "text": "  a \n\t b  "}
    )

    assert result["result"] == "a b"


@pytest.mark.asyncio
async def test_text_transform_case_requires_case_argument():
    with pytest.raises(ToolInputError):
        await text_tool.text_handler(
            {"operation": "transform_case", "text": "AbC"}
        )

    result = await text_tool.text_handler(
        {"operation": "transform_case", "text": "AbC", "case": "upper"}
    )
    assert result["result"] == "ABC"


@pytest.mark.asyncio
async def test_text_truncate_requires_max_length():
    with pytest.raises(ToolInputError):
        await text_tool.text_handler(
            {"operation": "truncate", "text": "abcdef"}
        )

    result = await text_tool.text_handler(
        {"operation": "truncate", "text": "abcdef", "max_length": 3}
    )
    assert result == {
        "operation": "truncate",
        "result": "abc",
        "truncated": True,
    }


@pytest.mark.asyncio
async def test_text_extracts_emails_and_urls():
    emails = await text_tool.text_handler(
        {
            "operation": "extract_emails",
            "text": "a@b.com c@d.org a@b.com",
        }
    )
    assert emails["items"] == ["a@b.com", "c@d.org"]

    urls = await text_tool.text_handler(
        {
            "operation": "extract_urls",
            "text": "see https://a.test/x and http://b.test",
        }
    )
    assert urls["items"] == ["http://b.test", "https://a.test/x"]


@pytest.mark.asyncio
async def test_text_split_and_unique_lines():
    source = "one\n\ntwo\ntwo\nthree"

    split = await text_tool.text_handler(
        {"operation": "split_lines", "text": source}
    )
    assert split["items"] == ["one", "two", "two", "three"]

    unique = await text_tool.text_handler(
        {"operation": "unique_lines", "text": source}
    )
    assert unique["items"] == ["one", "two", "three"]


@pytest.mark.asyncio
async def test_text_rejects_unknown_operation():
    with pytest.raises(ValidationError):
        await text_tool.text_handler(
            {"operation": "regex_whatever", "text": "x"}
        )


# ---------------------------------------------------------------------------
# Web search
# ---------------------------------------------------------------------------


class _FakeSearchClient:
    payload: ClassVar[dict] = {}
    called: ClassVar[dict] = {}

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        _FakeSearchClient.called = {
            "url": url,
            "params": params,
            "headers": headers,
        }
        return httpx.Response(
            200,
            json=_FakeSearchClient.payload,
            request=httpx.Request("GET", url),
        )


@pytest.mark.asyncio
async def test_web_search_is_disabled_by_default(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WEB_SEARCH_ENABLED", False)

    with pytest.raises(ToolConfigurationError):
        await web_search.web_search_handler({"query": "agentos"})


@pytest.mark.asyncio
async def test_web_search_requires_https_endpoint(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(settings, "WEB_SEARCH_ENDPOINT", "http://insecure.test")

    with pytest.raises(ToolConfigurationError):
        await web_search.web_search_handler({"query": "agentos"})


@pytest.mark.asyncio
async def test_web_search_returns_normalized_results(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(
        settings, "WEB_SEARCH_ENDPOINT", "https://search.test/api"
    )
    monkeypatch.setattr(settings, "WEB_SEARCH_MAX_RESULTS", 5)
    monkeypatch.setattr(web_search.httpx, "AsyncClient", _FakeSearchClient)

    _FakeSearchClient.payload = {
        "results": [
            {"title": "T1", "url": "https://a.test", "snippet": "S1"},
            {"name": "T2", "link": "https://b.test", "description": "S2"},
        ]
    }

    result = await web_search.web_search_handler({"query": "agentos"})

    assert result["count"] == 2
    assert result["results"][0]["title"] == "T1"
    assert result["results"][1]["url"] == "https://b.test"
    assert _FakeSearchClient.called["params"] == {
        "q": "agentos",
        "count": 5,
    }


@pytest.mark.asyncio
async def test_web_search_wraps_transport_errors(monkeypatch):
    from app.core.config import settings

    class _BrokenClient(_FakeSearchClient):
        async def get(self, url, params=None, headers=None):
            raise httpx.ConnectError("down")

    monkeypatch.setattr(settings, "WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(
        settings, "WEB_SEARCH_ENDPOINT", "https://search.test/api"
    )
    monkeypatch.setattr(web_search.httpx, "AsyncClient", _BrokenClient)

    with pytest.raises(ToolRequestError):
        await web_search.web_search_handler({"query": "agentos"})


# ---------------------------------------------------------------------------
# HTTP tool: SSRF defences
# ---------------------------------------------------------------------------


def _patch_resolution(monkeypatch, address):
    async def _fake(host):
        return [ipaddress.ip_address(address)]

    monkeypatch.setattr(http_tool, "_resolve_addresses", _fake)


@pytest.mark.asyncio
async def test_http_rejects_disallowed_scheme():
    with pytest.raises(ToolInputError):
        await http_tool._validate_url("ftp://example.test/")


@pytest.mark.asyncio
async def test_http_rejects_url_without_host():
    with pytest.raises(ToolInputError):
        await http_tool._validate_url("https:///path")


@pytest.mark.asyncio
async def test_http_rejects_embedded_credentials():
    with pytest.raises(ToolInputError):
        await http_tool._validate_url("https://user:pass@example.test/")


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.10",
        "172.16.0.1",
        "169.254.169.254",
        "::1",
        "::ffff:127.0.0.1",
    ],
)
@pytest.mark.asyncio
async def test_http_blocks_private_and_internal_addresses(monkeypatch, address):
    _patch_resolution(monkeypatch, address)

    with pytest.raises(ToolInputError):
        await http_tool._validate_url("https://internal.example.test/")


@pytest.mark.asyncio
async def test_http_allows_public_address(monkeypatch):
    _patch_resolution(monkeypatch, "93.184.216.34")

    # Should not raise.
    await http_tool._validate_url("https://example.test/")


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.test"},
        {"X-Api-Key": "a\nb"},
        {"X-Long": "x" * 2000},
    ],
)
def test_http_rejects_dangerous_request_headers(headers):
    with pytest.raises(ValidationError):
        http_tool.HttpRequestInput(url="https://example.test/", headers=headers)


def test_http_rejects_too_many_request_headers():
    with pytest.raises(ValidationError):
        http_tool.HttpRequestInput(
            url="https://example.test/",
            headers={f"X-{i}": "v" for i in range(50)},
        )


class _FakeResponse:
    def __init__(self, status_code=200, content=b"hello", headers=None, url="https://example.test/"):
        self.status_code = status_code
        self._content = content
        self.headers = httpx.Headers(headers or {"content-type": "text/plain"})
        self.url = httpx.URL(url)
        self.is_redirect = 300 <= status_code < 400
        self.elapsed = dt.timedelta(milliseconds=12)

    async def aiter_bytes(self):
        yield self._content


class _FakeStream:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *exc):
        return False


class _FakeHttpClient:
    responses: ClassVar[list] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def stream(self, method, url, **kwargs):
        response = self.responses.pop(0)
        return _FakeStream(response)


@pytest.mark.asyncio
async def test_http_successful_request_is_bounded_and_captured(monkeypatch):
    _patch_resolution(monkeypatch, "93.184.216.34")
    monkeypatch.setattr(http_tool.httpx, "AsyncClient", _FakeHttpClient)

    _FakeHttpClient.responses = [
        _FakeResponse(200, b"hello world", {"content-type": "text/plain"})
    ]

    result = await http_tool.http_handler({"url": "https://example.test/"})

    assert result["status_code"] == 200
    assert result["body"] == "hello world"
    assert result["truncated"] is False


@pytest.mark.asyncio
async def test_http_response_body_is_truncated(monkeypatch):
    _patch_resolution(monkeypatch, "93.184.216.34")
    monkeypatch.setattr(http_tool.httpx, "AsyncClient", _FakeHttpClient)
    monkeypatch.setattr(
        http_tool.settings, "HTTP_TOOL_MAX_RESPONSE_BYTES", 1_024
    )

    _FakeHttpClient.responses = [_FakeResponse(200, b"x" * 5_000)]

    result = await http_tool.http_handler({"url": "https://example.test/"})

    assert result["truncated"] is True
    assert len(result["body"].encode("utf-8")) <= 1_024


@pytest.mark.asyncio
async def test_http_redirect_is_revalidated(monkeypatch):
    _patch_resolution(monkeypatch, "93.184.216.34")
    monkeypatch.setattr(http_tool.httpx, "AsyncClient", _FakeHttpClient)

    _FakeHttpClient.responses = [
        _FakeResponse(
            302,
            b"",
            {"location": "https://internal.example.test/secret"},
        )
    ]

    # The first hop resolves publicly, the redirect target does not.
    calls = {"count": 0}

    async def _resolve(host):
        calls["count"] += 1

        if calls["count"] > 1:
            return [ipaddress.ip_address("127.0.0.1")]

        return [ipaddress.ip_address("93.184.216.34")]

    monkeypatch.setattr(http_tool, "_resolve_addresses", _resolve)

    with pytest.raises(ToolInputError):
        await http_tool.http_handler({"url": "https://example.test/"})


@pytest.mark.asyncio
async def test_http_sensitive_response_headers_are_stripped(monkeypatch):
    _patch_resolution(monkeypatch, "93.184.216.34")
    monkeypatch.setattr(http_tool.httpx, "AsyncClient", _FakeHttpClient)

    _FakeHttpClient.responses = [
        _FakeResponse(
            200,
            b"ok",
            {
                "content-type": "text/plain",
                "set-cookie": "session=secret",
                "X-Trace": "abc",
            },
        )
    ]

    result = await http_tool.http_handler({"url": "https://example.test/"})

    assert "set-cookie" not in result["headers"]
    assert result["headers"]["x-trace"] == "abc"
