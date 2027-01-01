"""Uniform API error envelope and request-correlation middleware.

Every error response managed by the application shares one machine-readable
shape::

    {"error": {"code": ..., "message": ..., "request_id": ..., "details": ...}}

``request_id`` is taken from the inbound ``X-Request-ID`` header when present
(bounded and validated) or generated per request, echoed back on every
response, and included in error payloads so a client report can be correlated
with server logs.
"""

import re
import uuid
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

REQUEST_ID_HEADER = "X-Request-ID"

MAX_REQUEST_ID_LENGTH = 128

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]+$")

_STATUS_CODES: dict[int, str] = {
    status.HTTP_400_BAD_REQUEST: "bad_request",
    status.HTTP_401_UNAUTHORIZED: "unauthorized",
    status.HTTP_403_FORBIDDEN: "forbidden",
    status.HTTP_404_NOT_FOUND: "not_found",
    status.HTTP_405_METHOD_NOT_ALLOWED: "method_not_allowed",
    status.HTTP_409_CONFLICT: "conflict",
    status.HTTP_422_UNPROCESSABLE_ENTITY: "validation_error",
    status.HTTP_429_TOO_MANY_REQUESTS: "rate_limited",
    status.HTTP_500_INTERNAL_SERVER_ERROR: "internal_error",
    status.HTTP_503_SERVICE_UNAVAILABLE: "service_unavailable",
}


def get_request_id(request: Request) -> str:
    """Return the correlation id for the request, creating one if needed."""

    request_id = getattr(request.state, "request_id", None)

    if not isinstance(request_id, str) or not request_id:
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id

    return request_id


def _error_response(
    request: Request,
    *,
    status_code: int,
    message: str,
    details: Any = None,
) -> JSONResponse:
    payload = {
        "error": {
            "code": _STATUS_CODES.get(status_code, "http_error"),
            "message": message,
            "request_id": get_request_id(request),
            "details": details,
        }
    }

    return JSONResponse(status_code=status_code, content=payload)


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Attach a correlation id to every request and response."""

    async def dispatch(self, request: Request, call_next):
        incoming = request.headers.get(REQUEST_ID_HEADER)

        if (
            incoming
            and len(incoming) <= MAX_REQUEST_ID_LENGTH
            and _REQUEST_ID_PATTERN.fullmatch(incoming)
        ):
            request.state.request_id = incoming
        else:
            request.state.request_id = uuid.uuid4().hex

        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request.state.request_id

        return response


async def http_exception_handler(
    request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    detail = exc.detail

    if isinstance(detail, str):
        message = detail
    elif detail is None:
        message = "The request could not be completed."
    else:
        message = "The request could not be completed."

    response = _error_response(
        request,
        status_code=exc.status_code,
        message=message,
    )

    if exc.headers:
        for header, value in exc.headers.items():
            response.headers[header] = value

    return response


async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    details = [
        {
            "loc": [str(part) for part in error.get("loc", ())],
            "msg": str(error.get("msg", "Invalid value.")),
            "type": str(error.get("type", "value_error")),
        }
        for error in exc.errors()
    ]

    return _error_response(
        request,
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        message="The request is invalid.",
        details=details,
    )


async def unhandled_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    return _error_response(
        request,
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        message="An unexpected error occurred.",
    )


def register_error_handlers(app: FastAPI) -> None:
    """Install the uniform error envelope on the application."""

    app.add_exception_handler(
        StarletteHTTPException,
        http_exception_handler,
    )
    app.add_exception_handler(
        RequestValidationError,
        validation_exception_handler,
    )
    app.add_exception_handler(
        Exception,
        unhandled_exception_handler,
    )
