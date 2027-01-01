"""Unit tests for configurable runtime limits."""

import pytest

from app.services.runtime_service.limits import RuntimeLimits


def test_defaults_are_within_bounds():
    limits = RuntimeLimits()

    assert limits.max_iterations >= 1
    assert limits.max_tool_calls >= 0
    assert limits.max_duration_seconds > 0
    assert limits.max_model_response_bytes > 0
    assert limits.max_context_messages >= 1
    assert limits.max_context_bytes > 0


def test_from_settings_mirrors_configuration(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "AGENT_MAX_ITERATIONS", 5)
    monkeypatch.setattr(settings, "AGENT_MAX_TOOL_CALLS", 3)
    monkeypatch.setattr(settings, "AGENT_MAX_TASK_DURATION_SECONDS", 60)
    monkeypatch.setattr(settings, "AGENT_MAX_MODEL_RESPONSE_BYTES", 4096)
    monkeypatch.setattr(settings, "AGENT_MAX_CONTEXT_MESSAGES", 10)
    monkeypatch.setattr(settings, "AGENT_MAX_CONTEXT_BYTES", 8192)

    limits = RuntimeLimits.from_settings()

    assert limits == RuntimeLimits(
        max_iterations=5,
        max_tool_calls=3,
        max_duration_seconds=60,
        max_model_response_bytes=4096,
        max_context_messages=10,
        max_context_bytes=8192,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_iterations", 0),
        ("max_iterations", 51),
        ("max_tool_calls", -1),
        ("max_tool_calls", 101),
        ("max_duration_seconds", 0),
        ("max_duration_seconds", 3601),
        ("max_model_response_bytes", 100),
        ("max_context_messages", 0),
        ("max_context_bytes", 10),
    ],
)
def test_out_of_range_limits_are_rejected(field, value):
    with pytest.raises(ValueError):
        RuntimeLimits(**{field: value})
