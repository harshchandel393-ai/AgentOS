import json

import pytest

from app.workers.protocol import (
    PROTOCOL_VERSION,
    RESULT_SENTINEL,
    WorkerProtocolError,
    WorkerResult,
    decode_result,
    decode_task,
    encode_result,
    encode_task,
)

MAX = 262_144


def test_encode_decode_task_round_trip():
    payload = encode_task(
        handler_name="search.handler",
        arguments={"query": "agentos", "limit": 5},
    )

    task = decode_task(payload, max_bytes=MAX)

    assert task.handler_name == "search.handler"
    assert task.arguments == {"query": "agentos", "limit": 5}


def test_encode_task_rejects_blank_handler_name():
    with pytest.raises(WorkerProtocolError, match="handler_name"):
        encode_task(handler_name="   ", arguments={})


def test_encode_task_rejects_non_dict_arguments():
    with pytest.raises(WorkerProtocolError, match="JSON object"):
        encode_task(handler_name="h", arguments=["not", "a", "dict"])


def test_decode_task_rejects_non_string_payload():
    with pytest.raises(WorkerProtocolError, match="must be text"):
        decode_task(123, max_bytes=MAX)  # type: ignore[arg-type]


def test_decode_task_rejects_malformed_json():
    with pytest.raises(WorkerProtocolError, match="valid JSON"):
        decode_task("{not json", max_bytes=MAX)


def test_decode_task_rejects_non_object_payload():
    with pytest.raises(WorkerProtocolError, match="JSON object"):
        decode_task("[1, 2, 3]", max_bytes=MAX)


def test_decode_task_rejects_wrong_version():
    payload = (
        '{"version": 999, "handler_name": "h", "arguments": {}}'
    )

    with pytest.raises(WorkerProtocolError, match="version"):
        decode_task(payload, max_bytes=MAX)


def test_decode_task_rejects_oversized_payload():
    payload = encode_task(
        handler_name="h",
        arguments={"blob": "x" * 100},
    )

    with pytest.raises(WorkerProtocolError, match="size limit"):
        decode_task(payload, max_bytes=10)


def test_decode_task_rejects_non_dict_arguments():
    payload = json.dumps(
        {
            "version": PROTOCOL_VERSION,
            "handler_name": "h",
            "arguments": [],
        }
    )

    with pytest.raises(WorkerProtocolError, match="JSON object"):
        decode_task(payload, max_bytes=MAX)


def test_encode_result_is_sentinel_prefixed():
    encoded = encode_result(WorkerResult(ok=True, result={"status": "ok"}))

    assert encoded.startswith(RESULT_SENTINEL)
    assert "\n" not in encoded


def test_decode_result_round_trip_success():
    encoded = encode_result(WorkerResult(ok=True, result={"value": 42}))
    raw = encoded[len(RESULT_SENTINEL):]

    result = decode_result(raw, max_bytes=MAX)

    assert result.ok is True
    assert result.result == {"value": 42}
    assert result.error_code is None


def test_decode_result_round_trip_failure():
    encoded = encode_result(
        WorkerResult(
            ok=False,
            error_code="handler_execution_failed",
            error_message="The trusted tool handler failed.",
        )
    )
    raw = encoded[len(RESULT_SENTINEL):]

    result = decode_result(raw, max_bytes=MAX)

    assert result.ok is False
    assert result.error_code == "handler_execution_failed"
    assert result.result is None


def test_decode_result_defaults_error_code_when_missing():
    raw = json.dumps(
        {
            "version": PROTOCOL_VERSION,
            "ok": False,
            "result": None,
            "error_code": None,
            "error_message": None,
        }
    )

    result = decode_result(raw, max_bytes=MAX)

    assert result.ok is False
    assert result.error_code == "handler_error"


def test_decode_result_rejects_malformed_json():
    with pytest.raises(WorkerProtocolError, match="valid JSON"):
        decode_result("not json", max_bytes=MAX)


def test_decode_result_rejects_non_boolean_ok():
    raw = json.dumps(
        {"version": PROTOCOL_VERSION, "ok": "yes", "result": {}}
    )

    with pytest.raises(WorkerProtocolError, match="boolean"):
        decode_result(raw, max_bytes=MAX)


def test_decode_result_rejects_success_without_object():
    raw = json.dumps(
        {"version": PROTOCOL_VERSION, "ok": True, "result": None}
    )

    with pytest.raises(WorkerProtocolError, match="JSON object"):
        decode_result(raw, max_bytes=MAX)


def test_decode_result_rejects_wrong_version():
    raw = '{"version": 0, "ok": true, "result": {}}'

    with pytest.raises(WorkerProtocolError, match="version"):
        decode_result(raw, max_bytes=MAX)


def test_decode_result_rejects_oversized_payload():
    raw = json.dumps(
        {
            "version": PROTOCOL_VERSION,
            "ok": True,
            "result": {"v": "x" * 100},
        }
    )

    with pytest.raises(WorkerProtocolError, match="size limit"):
        decode_result(raw, max_bytes=10)


def test_decode_result_rejects_non_string_error_code():
    raw = json.dumps(
        {
            "version": PROTOCOL_VERSION,
            "ok": False,
            "result": None,
            "error_code": 7,
        }
    )

    with pytest.raises(WorkerProtocolError, match="error_code"):
        decode_result(raw, max_bytes=MAX)
