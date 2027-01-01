import asyncio
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

from app.core.config import settings
from app.services.execution_service.handlers import HandlerRegistration
from app.workers import dispatcher as dispatcher_module
from app.workers.dispatcher import (
    HandlerDispatcher,
    InProcessDispatcher,
    SubprocessDispatcher,
    WorkerDispatchError,
    _build_preexec_fn,
    dispatch_handler,
    get_dispatcher,
    reset_dispatcher,
)
from app.workers.protocol import RESULT_SENTINEL, WorkerResult, encode_result

HANDLERS_MODULE = "tests.worker_handler_fixture"
BACKEND_DIR = str(Path(__file__).resolve().parents[2])


class EchoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = "hi"


async def _dummy_handler(arguments):  # pragma: no cover - never invoked
    return {"status": "ok"}


def _registration(name: str) -> HandlerRegistration:
    return HandlerRegistration(
        handler=_dummy_handler,
        argument_model=EchoArguments,
        name=name,
    )


@pytest.fixture(autouse=True)
def reset_global_dispatcher():
    reset_dispatcher()
    yield
    reset_dispatcher()


# ---------------------------------------------------------------------------
# In-process dispatcher
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_in_process_dispatcher_runs_handler():
    seen = {}

    async def handler(arguments):
        seen.update(arguments)
        return {"status": "ok"}

    registration = HandlerRegistration(
        handler=handler,
        argument_model=EchoArguments,
        name="local.handler",
    )

    result = await InProcessDispatcher().dispatch(
        registration=registration,
        arguments={"message": "hello"},
    )

    assert result == {"status": "ok"}
    assert seen == {"message": "hello"}


def test_in_process_dispatcher_satisfies_protocol():
    assert isinstance(InProcessDispatcher(), HandlerDispatcher)
    assert isinstance(SubprocessDispatcher(), HandlerDispatcher)


# ---------------------------------------------------------------------------
# Dispatcher selection
# ---------------------------------------------------------------------------


def test_get_dispatcher_defaults_to_in_process(monkeypatch):
    monkeypatch.setattr(settings, "WORKER_MODE", "in_process")

    assert isinstance(get_dispatcher(), InProcessDispatcher)


def test_get_dispatcher_selects_subprocess_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "WORKER_MODE", "subprocess")
    monkeypatch.setattr(settings, "WORKER_HANDLERS_MODULE", HANDLERS_MODULE)

    dispatcher = get_dispatcher()

    assert isinstance(dispatcher, SubprocessDispatcher)
    assert dispatcher.handlers_module == HANDLERS_MODULE


def test_get_dispatcher_is_cached():
    assert get_dispatcher() is get_dispatcher()


@pytest.mark.asyncio
async def test_dispatch_handler_uses_configured_backend(monkeypatch):
    calls = []

    async def handler(arguments):
        calls.append(arguments)
        return {"ok": True}

    registration = HandlerRegistration(
        handler=handler,
        argument_model=EchoArguments,
        name="cached.handler",
    )

    result = await dispatch_handler(
        registration=registration,
        arguments={"message": "x"},
    )

    assert result == {"ok": True}
    assert calls == [{"message": "x"}]


# ---------------------------------------------------------------------------
# Resource-limit helper
# ---------------------------------------------------------------------------


def test_build_preexec_fn_returns_none_without_limits():
    assert (
        _build_preexec_fn(memory_limit_mb=0, cpu_time_limit_seconds=0) is None
    )


def test_build_preexec_fn_is_none_on_windows(monkeypatch):
    monkeypatch.setattr(dispatcher_module.os, "name", "nt")

    assert (
        _build_preexec_fn(memory_limit_mb=128, cpu_time_limit_seconds=5)
        is None
    )


# ---------------------------------------------------------------------------
# Subprocess result parsing (no child process)
# ---------------------------------------------------------------------------


def test_parse_output_reads_sentinel_result():
    dispatcher = SubprocessDispatcher()
    stdout = (
        "noise on stdout\n"
        + encode_result(WorkerResult(ok=True, result={"value": 1}))
        + "\n"
    ).encode("utf-8")

    assert dispatcher._parse_output(stdout) == {"value": 1}


def test_parse_output_raises_without_result_line():
    dispatcher = SubprocessDispatcher()

    with pytest.raises(WorkerDispatchError, match="did not return a result"):
        dispatcher._parse_output(b"just some logs\n")


def test_parse_output_raises_on_error_result():
    dispatcher = SubprocessDispatcher()
    stdout = (
        encode_result(
            WorkerResult(
                ok=False,
                error_code="handler_execution_failed",
                error_message="The trusted tool handler failed.",
            )
        )
        + "\n"
    ).encode("utf-8")

    with pytest.raises(WorkerDispatchError, match="handler failed"):
        dispatcher._parse_output(stdout)


# ---------------------------------------------------------------------------
# Subprocess dispatch guards
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_subprocess_requires_named_registration():
    dispatcher = SubprocessDispatcher(handlers_module=HANDLERS_MODULE)

    with pytest.raises(WorkerDispatchError, match="named handler"):
        await dispatcher.dispatch(
            registration=_registration(""),
            arguments={"message": "hi"},
        )


@pytest.mark.asyncio
async def test_subprocess_rejects_oversized_task():
    dispatcher = SubprocessDispatcher(
        handlers_module=HANDLERS_MODULE,
        max_task_bytes=8,
    )

    with pytest.raises(WorkerDispatchError, match="size limit"):
        await dispatcher.dispatch(
            registration=_registration("fixture.echo"),
            arguments={"message": "a-very-long-message-value"},
        )


# ---------------------------------------------------------------------------
# Subprocess dispatch (real child process)
# ---------------------------------------------------------------------------


def _subprocess_dispatcher(**overrides) -> SubprocessDispatcher:
    options = {
        "handlers_module": HANDLERS_MODULE,
        "timeout_seconds": 30.0,
        "working_directory": BACKEND_DIR,
    }
    options.update(overrides)
    return SubprocessDispatcher(**options)


@pytest.mark.asyncio
async def test_subprocess_dispatches_registered_handler():
    dispatcher = _subprocess_dispatcher()

    result = await dispatcher.dispatch(
        registration=_registration("fixture.echo"),
        arguments={"message": "hello-worker"},
    )

    assert result == {"echo": "hello-worker"}


@pytest.mark.asyncio
async def test_subprocess_rejects_unregistered_handler():
    dispatcher = _subprocess_dispatcher()

    with pytest.raises(WorkerDispatchError):
        await dispatcher.dispatch(
            registration=_registration("fixture.missing"),
            arguments={"message": "hi"},
        )


@pytest.mark.asyncio
async def test_subprocess_reports_handler_failure():
    dispatcher = _subprocess_dispatcher()

    with pytest.raises(WorkerDispatchError):
        await dispatcher.dispatch(
            registration=_registration("fixture.failing"),
            arguments={"message": "hi"},
        )


@pytest.mark.asyncio
async def test_subprocess_rejects_non_object_output():
    dispatcher = _subprocess_dispatcher()

    with pytest.raises(WorkerDispatchError):
        await dispatcher.dispatch(
            registration=_registration("fixture.nonobject"),
            arguments={"message": "hi"},
        )


@pytest.mark.asyncio
async def test_subprocess_enforces_timeout():
    dispatcher = _subprocess_dispatcher(timeout_seconds=0.5)

    with pytest.raises(TimeoutError):
        await dispatcher.dispatch(
            registration=_registration("fixture.slow"),
            arguments={"message": "hi"},
        )


@pytest.mark.asyncio
async def test_subprocess_cancellation_propagates():
    dispatcher = _subprocess_dispatcher(timeout_seconds=30.0)

    task = asyncio.create_task(
        dispatcher.dispatch(
            registration=_registration("fixture.slow"),
            arguments={"message": "hi"},
        )
    )

    await asyncio.sleep(0.5)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_subprocess_result_sentinel_present_in_protocol():
    # Sanity check that the child transport uses the documented sentinel.
    assert RESULT_SENTINEL == "__AGENTOS_WORKER_RESULT__"
