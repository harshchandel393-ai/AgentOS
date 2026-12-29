import math

import pytest

from app.services.audit_service import (
    _sanitize_metadata,
    record_audit_event,
)


def test_metadata_accepts_allowlisted_fields():
    metadata = {
        "action": "email.send",
        "status": "succeeded",
        "duration_ms": 125,
        "correlation_id": "request-123",
    }

    assert _sanitize_metadata(metadata) == metadata


def test_metadata_defaults_to_empty_dictionary():
    assert _sanitize_metadata(None) == {}


def test_metadata_rejects_non_dictionary():
    with pytest.raises(TypeError):
        _sanitize_metadata("invalid")


def test_metadata_rejects_unknown_sensitive_fields():
    with pytest.raises(ValueError):
        _sanitize_metadata(
            {
                "password": "secret",
            }
        )


def test_metadata_rejects_unknown_api_key_field():
    with pytest.raises(ValueError):
        _sanitize_metadata(
            {
                "api_key": "secret",
            }
        )


def test_metadata_rejects_too_many_fields():
    metadata = {
        f"field_{index}": index
        for index in range(21)
    }

    with pytest.raises(ValueError):
        _sanitize_metadata(metadata)


def test_metadata_rejects_long_strings():
    with pytest.raises(ValueError):
        _sanitize_metadata(
            {
                "action": "a" * 201,
            }
        )


@pytest.mark.parametrize(
    "value",
    [
        math.nan,
        math.inf,
        -math.inf,
    ],
)
def test_metadata_rejects_non_finite_numbers(value):
    with pytest.raises(ValueError):
        _sanitize_metadata(
            {
                "duration_ms": value,
            }
        )


def test_metadata_rejects_nested_objects():
    with pytest.raises(ValueError):
        _sanitize_metadata(
            {
                "action": {"nested": "value"},
            }
        )


def test_metadata_rejects_lists():
    with pytest.raises(ValueError):
        _sanitize_metadata(
            {
                "action": ["email.send"],
            }
        )


@pytest.mark.asyncio
async def test_audit_event_rejects_unknown_event_type():
    with pytest.raises(ValueError, match="Unsupported audit event type"):
        await record_audit_event(
            None,
            organization_id=None,
            actor_id=None,
            event_type="unknown.event",
            target_type="tool",
            target_id=None,
            outcome="success",
        )


@pytest.mark.asyncio
async def test_audit_event_rejects_unknown_target_type():
    with pytest.raises(ValueError, match="Unsupported audit target type"):
        await record_audit_event(
            None,
            organization_id=None,
            actor_id=None,
            event_type="permission.denied",
            target_type="unknown",
            target_id=None,
            outcome="denied",
        )


@pytest.mark.asyncio
async def test_audit_event_rejects_unknown_outcome():
    with pytest.raises(ValueError, match="Unsupported audit outcome"):
        await record_audit_event(
            None,
            organization_id=None,
            actor_id=None,
            event_type="permission.denied",
            target_type="tool",
            target_id=None,
            outcome="unknown",
        )

def test_metadata_rejects_free_form_text():
    with pytest.raises(ValueError, match="Invalid audit metadata string"):
        _sanitize_metadata(
            {
                "error_code": "password is secret",
            }
        )


def test_metadata_rejects_script_like_content():
    with pytest.raises(ValueError, match="Invalid audit metadata string"):
        _sanitize_metadata(
            {
                "action": "<script>alert(1)</script>",
            }
        )


@pytest.mark.asyncio
async def test_audit_event_rejects_non_string_target_id():
    with pytest.raises(TypeError, match="must be a string"):
        await record_audit_event(
            None,
            organization_id=None,
            actor_id=None,
            event_type="permission.denied",
            target_type="tool",
            target_id=123,
            outcome="denied",
        )


@pytest.mark.asyncio
async def test_audit_event_rejects_long_target_id():
    with pytest.raises(ValueError, match="too long"):
        await record_audit_event(
            None,
            organization_id=None,
            actor_id=None,
            event_type="permission.denied",
            target_type="tool",
            target_id="x" * 101,
            outcome="denied",
        )
