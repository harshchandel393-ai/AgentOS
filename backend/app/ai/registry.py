"""AI provider resolution.

The runtime obtains its provider through :func:`get_provider`. Production
builds the real adapter from settings; tests replace it with
:func:`set_provider` so no test ever needs provider credentials.
"""

from app.ai.errors import AIProviderConfigurationError
from app.ai.gemini import GeminiProvider
from app.ai.provider import AIProvider

_override: AIProvider | None = None


def _build_provider() -> AIProvider:
    from app.core.config import settings

    name = (settings.AI_PROVIDER or "").strip().lower()

    if name == "gemini":
        return GeminiProvider.from_settings()

    raise AIProviderConfigurationError(
        "Unsupported AI provider configuration."
    )


def get_provider() -> AIProvider:
    """Return the active provider (test override wins over settings)."""

    if _override is not None:
        return _override

    return _build_provider()


def set_provider(provider: AIProvider) -> None:
    """Install a provider override (used by tests and future integrations)."""

    global _override
    _override = provider


def reset_provider() -> None:
    """Remove any provider override and fall back to settings."""

    global _override
    _override = None
