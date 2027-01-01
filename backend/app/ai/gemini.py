"""Google Gemini provider adapter.

Credentials are read from the environment (``GEMINI_API_KEY``) and are only
ever sent in the ``x-goog-api-key`` request header. The key is never placed in
a URL, log line, error message, plan or API response.
"""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.errors import (
    AIProviderConfigurationError,
    AIProviderError,
    AIProviderInvalidResponseError,
    AIProviderTimeoutError,
    AIProviderUnavailableError,
)
from app.ai.provider import AIResponse, TokenUsage

GEMINI_API_BASE = "https://generativelanguage.googleapis.com"

# Status codes and transport errors that are safe to retry.
_TRANSIENT_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
_MAX_RETRIES_CEILING = 5
_MAX_TIMEOUT_SECONDS = 300.0


class GeminiProvider:
    """Async Gemini ``generateContent`` adapter with bounded retries."""

    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        retry_backoff_seconds: float = 0.5,
        max_output_tokens: int = 2048,
        base_url: str = GEMINI_API_BASE,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise AIProviderConfigurationError(
                "The AI provider credential is not configured."
            )

        if not isinstance(model, str) or not model.strip():
            raise AIProviderConfigurationError(
                "The AI model is not configured."
            )

        if not 0.0 < float(timeout_seconds) <= _MAX_TIMEOUT_SECONDS:
            raise AIProviderConfigurationError(
                "The AI provider timeout is out of range."
            )

        if not 0 <= int(max_retries) <= _MAX_RETRIES_CEILING:
            raise AIProviderConfigurationError(
                "The AI provider retry budget is out of range."
            )

        self._api_key = api_key.strip()
        self._model = model.strip()
        self._timeout_seconds = float(timeout_seconds)
        self._max_retries = int(max_retries)
        self._retry_backoff_seconds = max(float(retry_backoff_seconds), 0.0)
        self._max_output_tokens = max(int(max_output_tokens), 1)
        self._base_url = base_url.rstrip("/")
        self._client_factory = client_factory or self._new_client

    @classmethod
    def from_settings(cls) -> "GeminiProvider":
        from app.core.config import settings

        return cls(
            api_key=settings.GEMINI_API_KEY,
            model=settings.AI_MODEL,
            timeout_seconds=settings.AI_TIMEOUT_SECONDS,
            max_retries=settings.AI_MAX_RETRIES,
            retry_backoff_seconds=settings.AI_RETRY_BACKOFF_SECONDS,
            max_output_tokens=settings.AI_MAX_OUTPUT_TOKENS,
        )

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self._timeout_seconds)

    @property
    def model(self) -> str:
        return self._model

    def _build_payload(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel] | None,
        max_output_tokens: int | None,
    ) -> dict[str, Any]:
        generation_config: dict[str, Any] = {
            "temperature": 0.0,
            "maxOutputTokens": int(
                max_output_tokens or self._max_output_tokens
            ),
        }

        if response_schema is not None:
            generation_config["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }

        if system_instruction:
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction}]
            }

        return payload

    @staticmethod
    def _usage(raw: Any) -> TokenUsage:
        if not isinstance(raw, dict):
            return TokenUsage()

        def _coerce(key: str) -> int | None:
            value = raw.get(key)
            return value if isinstance(value, int) and value >= 0 else None

        return TokenUsage(
            prompt_tokens=_coerce("promptTokenCount"),
            completion_tokens=_coerce("candidatesTokenCount"),
            total_tokens=_coerce("totalTokenCount"),
        )

    def _parse(
        self,
        body: Any,
        response_schema: type[BaseModel] | None,
    ) -> AIResponse:
        if not isinstance(body, dict):
            raise AIProviderInvalidResponseError(
                "The AI provider returned an unexpected response."
            )

        candidates = body.get("candidates")

        if not isinstance(candidates, list) or not candidates:
            raise AIProviderInvalidResponseError(
                "The AI provider returned no completion."
            )

        first = candidates[0]
        content = first.get("content") if isinstance(first, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None

        text_parts = []
        if isinstance(parts, list):
            for part in parts:
                if isinstance(part, dict) and isinstance(
                    part.get("text"), str
                ):
                    text_parts.append(part["text"])

        text = "".join(text_parts)

        if not text.strip():
            raise AIProviderInvalidResponseError(
                "The AI provider returned an empty completion."
            )

        structured: dict[str, Any] | None = None

        if response_schema is not None:
            try:
                decoded = json.loads(text)
            except (json.JSONDecodeError, TypeError) as exc:
                raise AIProviderInvalidResponseError(
                    "The AI provider returned malformed JSON."
                ) from exc

            try:
                structured = response_schema.model_validate(
                    decoded
                ).model_dump(mode="json")
            except ValidationError as exc:
                raise AIProviderInvalidResponseError(
                    "The AI provider response failed validation."
                ) from exc

        return AIResponse(
            text=text,
            model=self._model,
            provider=self.name,
            usage=self._usage(body.get("usageMetadata")),
            structured=structured,
        )

    async def generate(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel] | None = None,
        max_output_tokens: int | None = None,
    ) -> AIResponse:
        payload = self._build_payload(
            system_instruction=system_instruction,
            prompt=prompt,
            response_schema=response_schema,
            max_output_tokens=max_output_tokens,
        )

        url = f"{self._base_url}/v1beta/models/{self._model}:generateContent"
        headers = {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
        }

        last_error: AIProviderError | None = None

        for attempt in range(self._max_retries + 1):
            try:
                async with self._client_factory() as client:
                    response = await client.post(
                        url,
                        headers=headers,
                        json=payload,
                    )
            except httpx.TimeoutException:
                last_error = AIProviderTimeoutError(
                    "The AI provider request timed out."
                )
            except httpx.HTTPError:
                last_error = AIProviderUnavailableError(
                    "The AI provider is currently unreachable."
                )
            else:
                if response.status_code in _TRANSIENT_STATUS_CODES:
                    last_error = AIProviderUnavailableError(
                        "The AI provider is temporarily unavailable "
                        f"(status {response.status_code})."
                    )
                elif response.status_code >= 400:
                    raise AIProviderError(
                        "The AI provider rejected the request "
                        f"(status {response.status_code})."
                    )
                else:
                    return self._parse(
                        self._decode_body(response),
                        response_schema,
                    )

            if attempt < self._max_retries:
                await asyncio.sleep(
                    self._retry_backoff_seconds * (2**attempt)
                )

        assert last_error is not None
        raise last_error

    @staticmethod
    def _decode_body(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            raise AIProviderInvalidResponseError(
                "The AI provider returned a malformed response."
            ) from exc
