"""Provider-agnostic AI interface.

The runtime only depends on the :class:`AIProvider` protocol so that provider
implementations (and test doubles) remain interchangeable. Provider
credentials live exclusively in the environment; they are never part of any
message, plan or API response.
"""

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel


@dataclass(frozen=True)
class TokenUsage:
    """Token accounting reported by the provider, when available."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class AIResponse:
    """A single provider completion.

    ``structured`` holds the schema-validated payload when a response schema
    was requested, otherwise it is ``None``.
    """

    text: str
    model: str
    provider: str
    usage: TokenUsage
    structured: dict[str, Any] | None = None


@runtime_checkable
class AIProvider(Protocol):
    """Minimal async completion interface used by the agent runtime."""

    name: str

    async def generate(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel] | None = None,
        max_output_tokens: int | None = None,
    ) -> AIResponse:
        """Return a completion for ``prompt``.

        When ``response_schema`` is supplied the provider must return a
        JSON payload that validates against it, surfacing a
        :class:`AIProviderInvalidResponseError` otherwise.
        """
        ...
