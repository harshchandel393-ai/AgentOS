"""Configurable runtime limits and validation.

Bounds are deliberately narrow so a misconfigured environment can never open
an unbounded reasoning loop, tool-call storm or oversized context.
"""

from dataclasses import dataclass

MIN_ITERATIONS = 1
MAX_ITERATIONS_CEILING = 50
MIN_TOOL_CALLS = 0
MAX_TOOL_CALLS_CEILING = 100
MIN_DURATION_SECONDS = 5
MAX_DURATION_SECONDS_CEILING = 3600
MIN_MODEL_RESPONSE_BYTES = 1024
MAX_MODEL_RESPONSE_BYTES_CEILING = 1_048_576
MIN_CONTEXT_MESSAGES = 1
MAX_CONTEXT_MESSAGES_CEILING = 500
MIN_CONTEXT_BYTES = 4096
MAX_CONTEXT_BYTES_CEILING = 1_048_576


@dataclass(frozen=True)
class RuntimeLimits:
    """Per-task hard limits enforced by the agent runtime."""

    max_iterations: int = 8
    max_tool_calls: int = 12
    max_duration_seconds: int = 120
    max_model_response_bytes: int = 32_768
    max_context_messages: int = 40
    max_context_bytes: int = 65_536

    def __post_init__(self) -> None:
        checks = (
            (
                self.max_iterations,
                MIN_ITERATIONS,
                MAX_ITERATIONS_CEILING,
                "max_iterations",
            ),
            (
                self.max_tool_calls,
                MIN_TOOL_CALLS,
                MAX_TOOL_CALLS_CEILING,
                "max_tool_calls",
            ),
            (
                self.max_duration_seconds,
                MIN_DURATION_SECONDS,
                MAX_DURATION_SECONDS_CEILING,
                "max_duration_seconds",
            ),
            (
                self.max_model_response_bytes,
                MIN_MODEL_RESPONSE_BYTES,
                MAX_MODEL_RESPONSE_BYTES_CEILING,
                "max_model_response_bytes",
            ),
            (
                self.max_context_messages,
                MIN_CONTEXT_MESSAGES,
                MAX_CONTEXT_MESSAGES_CEILING,
                "max_context_messages",
            ),
            (
                self.max_context_bytes,
                MIN_CONTEXT_BYTES,
                MAX_CONTEXT_BYTES_CEILING,
                "max_context_bytes",
            ),
        )

        for value, lower, upper, name in checks:
            if not isinstance(value, int) or not lower <= value <= upper:
                raise ValueError(
                    f"{name} must be an integer between "
                    f"{lower} and {upper}."
                )

    @classmethod
    def from_settings(cls) -> "RuntimeLimits":
        from app.core.config import settings

        return cls(
            max_iterations=settings.AGENT_MAX_ITERATIONS,
            max_tool_calls=settings.AGENT_MAX_TOOL_CALLS,
            max_duration_seconds=settings.AGENT_MAX_TASK_DURATION_SECONDS,
            max_model_response_bytes=settings.AGENT_MAX_MODEL_RESPONSE_BYTES,
            max_context_messages=settings.AGENT_MAX_CONTEXT_MESSAGES,
            max_context_bytes=settings.AGENT_MAX_CONTEXT_BYTES,
        )
