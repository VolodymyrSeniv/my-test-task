"""Request id and the request.finished record, as a pure ASGI middleware (research.md R9).

Not BaseHTTPMiddleware: it runs the endpoint in another task, so context variables set
here would not reach it reliably.
"""

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.log import request_id

logger = logging.getLogger("app.request")

_HEADER = b"x-request-id"
# The client's id is echoed and stamped on every log record of the request, so only a short,
# plain form is accepted (contracts/http-api.md); anything else gets a generated id.
_SAFE_REQUEST_ID = re.compile(rb"[A-Za-z0-9._-]{1,128}")
_INTERNAL_ERROR = json.dumps({"detail": "Internal Server Error", "code": "internal_error"}).encode()


@dataclass
class _Outcome:
    # Set by the domain error handler: the level app.errors assigns to this 4xx.
    expected_failure_level: int | None = None


# No default: the domain error handler only ever runs inside this middleware.
_outcome: ContextVar[_Outcome] = ContextVar("request_outcome")


def report_expected_failure(level: int) -> None:
    """Record the log level of a mapped domain error for this request's request.finished.

    The exception handler calls this instead of logging itself, so a domain 4xx produces one
    request.finished record (plus the service's business event), not two.
    """
    _outcome.get().expected_failure_level = level


def _level(status: int, outcome: _Outcome) -> int:
    if status < 400:
        return logging.INFO
    if outcome.expected_failure_level is not None:
        return outcome.expected_failure_level
    if status >= 500:
        return logging.ERROR
    # 422, an unknown route and other client errors the domain does not map.
    return logging.WARNING


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope["headers"]:
        if name == _HEADER and _SAFE_REQUEST_ID.fullmatch(value):
            return bytes(value).decode("ascii")
    return None


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = _incoming_request_id(scope) or uuid.uuid4().hex
        rid_token = request_id.set(rid)
        outcome = _Outcome()
        outcome_token = _outcome.set(outcome)
        status: int | None = None
        started = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [*message.get("headers", []), (_HEADER, rid.encode("latin-1"))]
                message = {**message, "headers": headers}
            await send(message)

        def finished(level: int, final_status: int | None, exc_info: bool = False) -> None:
            logger.log(
                level,
                "request.finished",
                exc_info=True if exc_info else None,
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": final_status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )

        try:
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception:
                if status is not None:
                    # The status line is already out; all that is left is to log and let the
                    # server drop the connection.
                    finished(logging.ERROR, status, exc_info=True)
                    raise
                finished(logging.ERROR, 500, exc_info=True)
                # Starlette's ServerErrorMiddleware sits outside this one and would answer
                # without X-Request-ID, so the 500 is sent here.
                await send_with_request_id(
                    {
                        "type": "http.response.start",
                        "status": 500,
                        "headers": [(b"content-type", b"application/json")],
                    }
                )
                await send_with_request_id({"type": "http.response.body", "body": _INTERNAL_ERROR})
                return
            if status is None:
                # The app returned without a response (e.g. the client went away first):
                # nothing to answer, but the request is still accounted for.
                finished(logging.WARNING, None)
                return
            finished(_level(status, outcome), status)
        finally:
            _outcome.reset(outcome_token)
            request_id.reset(rid_token)
