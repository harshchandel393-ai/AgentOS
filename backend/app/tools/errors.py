"""Shared error types for the built-in trusted tool handlers.

All messages are safe to surface to operators: they never contain credentials,
request bodies or raw tool output.
"""


class ToolError(Exception):
    """Base class for built-in tool failures."""


class ToolInputError(ToolError):
    """Raised when validated tool input cannot be processed safely."""


class ToolConfigurationError(ToolError):
    """Raised when a tool is not configured for live use."""


class ToolRequestError(ToolError):
    """Raised when an outbound request is rejected or fails."""
