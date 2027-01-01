"""Safe, provider-agnostic AI errors.

Every message produced here is safe to log: provider credentials, request
bodies and raw provider responses are never included.
"""


class AIProviderError(Exception):
    """Base class for AI provider failures."""


class AIProviderConfigurationError(AIProviderError):
    """Raised when the provider is not configured (for example a missing key)."""


class AIProviderTimeoutError(AIProviderError):
    """Raised when the provider does not answer within the configured timeout."""


class AIProviderUnavailableError(AIProviderError):
    """Raised when transient provider failures persist after all retries."""


class AIProviderInvalidResponseError(AIProviderError):
    """Raised when a provider response is malformed or fails schema validation."""
