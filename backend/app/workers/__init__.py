"""Out-of-process tool handler worker infrastructure.

See :mod:`app.workers.dispatcher` for the isolation caveats. In short: the
subprocess backend provides serialization, an allowlist of handler names,
timeouts, cancellation and best-effort resource limits, but it is **not** a
complete security sandbox.
"""

from app.workers.dispatcher import (
    HandlerDispatcher,
    InProcessDispatcher,
    SubprocessDispatcher,
    WorkerDispatchError,
    dispatch_handler,
    get_dispatcher,
    reset_dispatcher,
)
from app.workers.protocol import (
    PROTOCOL_VERSION,
    RESULT_SENTINEL,
    WorkerProtocolError,
    WorkerResult,
    WorkerTask,
    decode_result,
    decode_task,
    encode_result,
    encode_task,
)

__all__ = [
    "PROTOCOL_VERSION",
    "RESULT_SENTINEL",
    "HandlerDispatcher",
    "InProcessDispatcher",
    "SubprocessDispatcher",
    "WorkerDispatchError",
    "WorkerProtocolError",
    "WorkerResult",
    "WorkerTask",
    "decode_result",
    "decode_task",
    "dispatch_handler",
    "encode_result",
    "encode_task",
    "get_dispatcher",
    "reset_dispatcher",
]
