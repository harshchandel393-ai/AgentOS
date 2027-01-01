"""Trusted-handler dispatch backends.

Two execution backends are provided:

* :class:`InProcessDispatcher` (default) - runs the handler coroutine in the
  API/worker process. This is the historical behaviour and is not "isolated".
* :class:`SubprocessDispatcher` - serializes the task, runs it in a separate
  interpreter process and transports a JSON result back.

Security note (read this before enabling ``WORKER_MODE=subprocess``)
--------------------------------------------------------------------
A plain child process is **not** a complete security sandbox. It shares the
host kernel, filesystem, network namespace and user account with the parent
unless the surrounding platform provides additional confinement. The
subprocess backend provides: explicit JSON-only task serialization, an
allowlist of registered handler names (no arbitrary code execution),
wall-clock timeouts, cancellation that kills the process, bounded result
transport and - on POSIX only - best-effort ``setrlimit`` resource limits.

For genuine isolation the deployment must add OS-level confinement that this
repository does not ship: a container / microVM per worker (Docker, gVisor,
Firecracker, Kata), seccomp + no-new-privileges + dropped capabilities,
cgroup v2 resource caps, a read-only root filesystem, a dedicated unprivileged
user and network egress restrictions. See the README for details.
"""

import asyncio
import contextlib
import os
import sys
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.core.config import settings
from app.services.execution_service.handlers import HandlerRegistration
from app.workers.protocol import (
    RESULT_SENTINEL,
    WorkerProtocolError,
    decode_result,
    encode_task,
)


class WorkerDispatchError(Exception):
    """Raised when a worker task cannot be dispatched or completed."""


@runtime_checkable
class HandlerDispatcher(Protocol):
    """Dispatch a validated handler invocation."""

    async def dispatch(
        self,
        *,
        registration: HandlerRegistration,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        ...


class InProcessDispatcher:
    """Run the handler coroutine inside the current process."""

    async def dispatch(
        self,
        *,
        registration: HandlerRegistration,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        return await registration.handler(arguments)


def _build_preexec_fn(
    *,
    memory_limit_mb: int,
    cpu_time_limit_seconds: int,
):
    """Return a POSIX-only ``preexec_fn`` applying best-effort limits.

    Returns ``None`` on platforms (e.g. Windows) without ``setrlimit``
    support or when no limits are configured. These limits are a safety net,
    not a security control.
    """

    if os.name == "nt":
        return None

    if memory_limit_mb <= 0 and cpu_time_limit_seconds <= 0:
        return None

    def _apply_limits() -> None:  # pragma: no cover - runs in child process
        import resource

        if cpu_time_limit_seconds > 0:
            cpu = cpu_time_limit_seconds
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))

        if memory_limit_mb > 0:
            limit = memory_limit_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    return _apply_limits


class SubprocessDispatcher:
    """Run the handler in a separate interpreter process.

    The child process is spawned as ``python -m app.workers.bootstrap``. Only
    a handler *name* and JSON arguments are sent; the child resolves the name
    against its own trusted registry, so task input can never introduce code.
    """

    def __init__(
        self,
        *,
        handlers_module: str = "",
        timeout_seconds: float = 30.0,
        max_task_bytes: int = 262_144,
        max_result_bytes: int = 262_144,
        memory_limit_mb: int = 0,
        cpu_time_limit_seconds: int = 0,
        python_executable: str | None = None,
        working_directory: str | None = None,
    ) -> None:
        self._handlers_module = handlers_module
        self._timeout_seconds = timeout_seconds
        self._max_task_bytes = max_task_bytes
        self._max_result_bytes = max_result_bytes
        self._python_executable = python_executable or sys.executable
        self._working_directory = working_directory or str(
            Path(__file__).resolve().parents[2]
        )
        self._preexec_fn = _build_preexec_fn(
            memory_limit_mb=memory_limit_mb,
            cpu_time_limit_seconds=cpu_time_limit_seconds,
        )

    @property
    def handlers_module(self) -> str:
        return self._handlers_module

    async def dispatch(
        self,
        *,
        registration: HandlerRegistration,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        handler_name = registration.name

        if not handler_name:
            raise WorkerDispatchError(
                "Subprocess dispatch requires a named handler registration."
            )

        try:
            task_payload = encode_task(
                handler_name=handler_name,
                arguments=arguments,
            )
        except WorkerProtocolError as exc:
            raise WorkerDispatchError(str(exc)) from exc

        encoded = task_payload.encode("utf-8")

        if len(encoded) > self._max_task_bytes:
            raise WorkerDispatchError("Task payload exceeds the size limit.")

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"

        if self._handlers_module:
            env["AGENTOS_WORKER_HANDLERS_MODULE"] = self._handlers_module

        spawn_kwargs: dict[str, Any] = {}
        if self._preexec_fn is not None:
            spawn_kwargs["preexec_fn"] = self._preexec_fn

        process = await asyncio.create_subprocess_exec(
            self._python_executable,
            "-m",
            "app.workers.bootstrap",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=self._working_directory,
            **spawn_kwargs,
        )

        try:
            stdout, _stderr = await asyncio.wait_for(
                process.communicate(encoded),
                timeout=self._timeout_seconds,
            )
        except TimeoutError:
            await self._terminate(process)
            raise TimeoutError(
                "The worker process exceeded its time limit."
            ) from None
        except asyncio.CancelledError:
            await self._terminate(process)
            raise

        return self._parse_output(stdout)

    def _parse_output(self, stdout: bytes) -> dict[str, Any]:
        text = stdout.decode("utf-8", errors="replace")

        result_line: str | None = None
        for line in text.splitlines():
            if line.startswith(RESULT_SENTINEL):
                result_line = line[len(RESULT_SENTINEL):]

        if result_line is None:
            raise WorkerDispatchError(
                "The worker process did not return a result."
            )

        try:
            result = decode_result(
                result_line,
                max_bytes=self._max_result_bytes,
            )
        except WorkerProtocolError as exc:
            raise WorkerDispatchError(str(exc)) from exc

        if not result.ok:
            raise WorkerDispatchError(
                result.error_message or "The worker handler failed."
            )

        assert result.result is not None  # guaranteed when ok is True
        return result.result

    async def _terminate(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                return

        with contextlib.suppress(Exception):
            await process.wait()


_dispatcher: HandlerDispatcher | None = None


def get_dispatcher() -> HandlerDispatcher:
    """Return the process-wide dispatcher selected by configuration."""

    global _dispatcher

    if _dispatcher is None:
        mode = (settings.WORKER_MODE or "in_process").strip().lower()

        if mode == "subprocess":
            _dispatcher = SubprocessDispatcher(
                handlers_module=settings.WORKER_HANDLERS_MODULE,
                timeout_seconds=settings.WORKER_TIMEOUT_SECONDS,
                max_task_bytes=settings.WORKER_MAX_TASK_BYTES,
                max_result_bytes=settings.WORKER_MAX_RESULT_BYTES,
                memory_limit_mb=settings.WORKER_MEMORY_LIMIT_MB,
                cpu_time_limit_seconds=settings.WORKER_CPU_TIME_LIMIT_SECONDS,
            )
        else:
            _dispatcher = InProcessDispatcher()

    return _dispatcher


def reset_dispatcher() -> None:
    """Drop the cached dispatcher (used by tests)."""

    global _dispatcher
    _dispatcher = None


async def dispatch_handler(
    *,
    registration: HandlerRegistration,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Dispatch through the configured backend."""

    return await get_dispatcher().dispatch(
        registration=registration,
        arguments=arguments,
    )
