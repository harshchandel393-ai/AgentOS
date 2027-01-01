"""Unit tests for the AI provider abstraction.

The Gemini adapter is exercised against an ``httpx.MockTransport`` so no real
credential or network call is ever required. Tests assert that credentials are
never leaked and that malformed provider output is rejected safely.
"""

import json

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from app.ai import registry
from app.ai.errors import (
    AIProviderConfigurationError,
    AIProviderError,
    AIProviderInvalidResponseError,
    AIProviderTimeoutError,
    AIProviderUnavailableError,
)
from app.ai.gemini import GeminiProvider
from app.ai.provider import AIResponse, TokenUsage

SECRET = "test-secret-api-key-do-not-leak"


@pytest.fixture(autouse=True)
def reset_provider_override():
    """Keep the process-wide provider override isolated per test."""

    registry.reset_provider()
    yield
    registry.reset_provider()


class PlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    response: str | None = None


def make_provider(handler, **overrides):
    """Build a provider whose client is backed by ``handler``."""

    def factory():
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=5.0,
        )

    options = {
        "api_key": SECRET,
        "model": "gemini-2.0-flash",
        "max_retries": 2,
        "retry_backoff_seconds": 0.0,
        "client_factory": factory,
    }
    options.update(overrides)
    return GeminiProvider(**options)


def completion_body(text: str, **extra):
    candidate = {"content": {"parts": [{"text": text}]}}
    body = {"candidates": [candidate]}
    body.update(extra)
    return body


# ---------------------------------------------------------------------------
# Credential hygiene
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["", "   "])
def test_missing_credential_is_rejected(key):
    with pytest.raises(AIProviderConfigurationError):
        GeminiProvider(api_key=key, model="gemini-2.0-flash")


def test_blank_model_is_rejected():
    with pytest.raises(AIProviderConfigurationError):
        GeminiProvider(api_key=SECRET, model="  ")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("timeout_seconds", 0.0),
        ("timeout_seconds", -1.0),
        ("timeout_seconds", 10_000.0),
        ("max_retries", -1),
        ("max_retries", 99),
    ],
)
def test_invalid_transport_options_are_rejected(field, value):
    with pytest.raises(AIProviderConfigurationError):
        GeminiProvider(
            api_key=SECRET,
            model="gemini-2.0-flash",
            **{field: value},
        )


@pytest.mark.asyncio
async def test_api_key_is_never_placed_in_url_or_errors():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        return httpx.Response(403, json={"error": "denied"})

    provider = make_provider(handler)

    with pytest.raises(AIProviderError) as excinfo:
        await provider.generate(system_instruction="sys", prompt="hi")

    assert SECRET not in str(excinfo.value)
    assert SECRET not in captured["url"]
    # The credential travels only in the dedicated header.
    assert captured["headers"]["x-goog-api-key"] == SECRET


# ---------------------------------------------------------------------------
# Successful generation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_generate_returns_text_and_token_usage():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["contents"][0]["parts"][0]["text"] == "hello"
        return httpx.Response(
            200,
            json=completion_body(
                "plain answer",
                usageMetadata={
                    "promptTokenCount": 11,
                    "candidatesTokenCount": 7,
                    "totalTokenCount": 18,
                },
            ),
        )

    provider = make_provider(handler)
    response = await provider.generate(
        system_instruction="sys",
        prompt="hello",
    )

    assert response.text == "plain answer"
    assert response.provider == "gemini"
    assert response.model == "gemini-2.0-flash"
    assert response.usage == TokenUsage(
        prompt_tokens=11,
        completion_tokens=7,
        total_tokens=18,
    )
    assert response.structured is None


@pytest.mark.asyncio
async def test_generate_returns_schema_validated_structured_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["generationConfig"]["responseMimeType"] == (
            "application/json"
        )
        return httpx.Response(
            200,
            json=completion_body('{"type": "final", "response": "done"}'),
        )

    provider = make_provider(handler)
    response = await provider.generate(
        system_instruction="sys",
        prompt="hello",
        response_schema=PlanModel,
    )

    assert response.structured == {"type": "final", "response": "done"}


@pytest.mark.asyncio
async def test_usage_is_empty_when_metadata_is_absent():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=completion_body("ok"))

    provider = make_provider(handler)
    response = await provider.generate(system_instruction="sys", prompt="hi")

    assert response.usage == TokenUsage()


# ---------------------------------------------------------------------------
# Invalid model output
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_malformed_json_with_schema_is_rejected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=completion_body("not json"))

    provider = make_provider(handler)

    with pytest.raises(AIProviderInvalidResponseError):
        await provider.generate(
            system_instruction="sys",
            prompt="hi",
            response_schema=PlanModel,
        )


@pytest.mark.asyncio
async def test_schema_validation_failure_is_rejected():
    def handler(request: httpx.Request) -> httpx.Response:
        # Missing the required "type" field.
        return httpx.Response(
            200,
            json=completion_body('{"response": "no type"}'),
        )

    provider = make_provider(handler)

    with pytest.raises(AIProviderInvalidResponseError):
        await provider.generate(
            system_instruction="sys",
            prompt="hi",
            response_schema=PlanModel,
        )


@pytest.mark.asyncio
async def test_non_json_body_is_rejected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"<html>gateway</html>",
            headers={"content-type": "text/html"},
        )

    provider = make_provider(handler)

    with pytest.raises(AIProviderInvalidResponseError):
        await provider.generate(system_instruction="sys", prompt="hi")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"candidates": []},
        {"candidates": [{}]},
        {"candidates": [{"content": {"parts": []}}]},
        {"candidates": [{"content": {"parts": [{"text": "   "}]}}]},
    ],
)
@pytest.mark.asyncio
async def test_empty_completions_are_rejected(body):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    provider = make_provider(handler)

    with pytest.raises(AIProviderInvalidResponseError):
        await provider.generate(system_instruction="sys", prompt="hi")


# ---------------------------------------------------------------------------
# Retries and transient failures
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_transient_status_is_retried_then_succeeds():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] < 3:
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(200, json=completion_body("recovered"))

    provider = make_provider(handler)
    response = await provider.generate(system_instruction="sys", prompt="hi")

    assert response.text == "recovered"
    assert attempts["count"] == 3


@pytest.mark.asyncio
async def test_transient_failures_exhaust_retries():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(429, json={"error": "rate limited"})

    provider = make_provider(handler, max_retries=2)

    with pytest.raises(AIProviderUnavailableError):
        await provider.generate(system_instruction="sys", prompt="hi")

    assert attempts["count"] == 3


@pytest.mark.asyncio
async def test_network_error_is_reported_as_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    provider = make_provider(handler, max_retries=0)

    with pytest.raises(AIProviderUnavailableError):
        await provider.generate(system_instruction="sys", prompt="hi")


@pytest.mark.asyncio
async def test_timeout_is_reported_as_timeout_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow")

    provider = make_provider(handler, max_retries=0)

    with pytest.raises(AIProviderTimeoutError):
        await provider.generate(system_instruction="sys", prompt="hi")


@pytest.mark.asyncio
async def test_client_error_is_not_retried():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(400, json={"error": "bad request"})

    provider = make_provider(handler)

    with pytest.raises(AIProviderError):
        await provider.generate(system_instruction="sys", prompt="hi")

    assert attempts["count"] == 1


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class StubProvider:
    name = "stub"

    async def generate(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema=None,
        max_output_tokens=None,
    ) -> AIResponse:
        return AIResponse(
            text="stub",
            model="stub",
            provider="stub",
            usage=TokenUsage(),
        )


def test_registry_override_round_trip():
    stub = StubProvider()

    try:
        registry.set_provider(stub)
        assert registry.get_provider() is stub
    finally:
        registry.reset_provider()


def test_registry_rejects_unsupported_provider(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "AI_PROVIDER", "not-a-provider")

    with pytest.raises(AIProviderConfigurationError):
        registry.get_provider()


def test_registry_requires_a_credential(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")

    with pytest.raises(AIProviderConfigurationError):
        registry.get_provider()
