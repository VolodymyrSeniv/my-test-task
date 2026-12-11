"""X-Request-ID on every response and the request.finished record (NFR-002, NFR-004, SC-008).

research.md R9: one request.finished per request; 2xx -> info, a domain 4xx -> the level
from app.errors (402/404 info, 409 warning), any other 4xx (422, unknown route) -> warning,
an unhandled exception -> error with traceback and a 500 internal_error that still carries
X-Request-ID.
"""

import logging
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

import httpx
import pytest
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import Receive, Scope, Send

from app.main import create_app
from tests.settings import make_settings

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
GHOST = uuid.UUID("00000000-0000-4000-8000-0000000000ff")

Call = Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]


async def _boom() -> None:
    raise RuntimeError("unexpected failure")


async def _boom_mid_stream() -> StreamingResponse:
    def chunks() -> Iterator[bytes]:
        yield b"partial"
        raise RuntimeError("failure after the response started")

    return StreamingResponse(chunks())


async def _unavailable() -> JSONResponse:
    return JSONResponse({"detail": "try later"}, status_code=503)


async def _silent(scope: Scope, receive: Receive, send: Send) -> None:
    """An ASGI app that returns without sending a response (as when the client is gone)."""


@pytest.fixture
async def client(migrated_database: str) -> AsyncIterator[httpx.AsyncClient]:
    """The real app plus two failing routes; app exceptions become responses, not raises."""
    app = create_app(make_settings(migrated_database, db_pool_size=5))
    app.add_api_route("/test/boom", _boom)
    app.add_api_route("/test/boom-mid-stream", _boom_mid_stream)
    app.add_api_route("/test/unavailable", _unavailable)
    app.mount("/test/silent", _silent)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await app.state.engine.dispose()


@pytest.fixture(autouse=True)
def info_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)


def _app_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name.startswith("app")]


def _finished(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
    [record] = [r for r in _app_records(caplog) if r.getMessage() == "request.finished"]
    return record


async def _topup(client: httpx.AsyncClient, payment_id: str = "pay-1") -> httpx.Response:
    return await client.post(
        "/topup", json={"user_id": str(ALICE), "payment_id": payment_id, "amount": 100}
    )


async def _done_generation(client: httpx.AsyncClient) -> str:
    await _topup(client)
    generation_id: str = (await client.post("/generations", json={"user_id": str(ALICE)})).json()[
        "id"
    ]
    await client.post(f"/generations/{generation_id}/complete", json={"ok": True})
    return generation_id


async def _balance(client: httpx.AsyncClient) -> httpx.Response:
    return await client.get("/balance", params={"user_id": str(ALICE)})


async def _no_credits(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post("/generations", json={"user_id": str(GHOST)})


async def _unknown_generation(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post(f"/generations/{uuid.uuid4()}/complete", json={"ok": True})


async def _payment_conflict(client: httpx.AsyncClient) -> httpx.Response:
    await _topup(client)
    return await client.post(
        "/topup", json={"user_id": str(GHOST), "payment_id": "pay-1", "amount": 100}
    )


async def _complete_conflict(client: httpx.AsyncClient) -> httpx.Response:
    generation_id = await _done_generation(client)
    return await client.post(f"/generations/{generation_id}/complete", json={"ok": False})


async def _invalid_body(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post("/topup", json={"user_id": str(ALICE), "amount": 0})


async def _unknown_route(client: httpx.AsyncClient) -> httpx.Response:
    return await client.get("/no-such-route")


async def _unhandled(client: httpx.AsyncClient) -> httpx.Response:
    return await client.get("/test/boom")


# (scenario, expected status, expected level of request.finished)
SCENARIOS = [
    pytest.param(_balance, 200, logging.INFO, id="200-ok"),
    pytest.param(_no_credits, 402, logging.INFO, id="402-insufficient-credits"),
    pytest.param(_unknown_generation, 404, logging.INFO, id="404-generation-not-found"),
    pytest.param(_payment_conflict, 409, logging.WARNING, id="409-payment-conflict"),
    pytest.param(_complete_conflict, 409, logging.WARNING, id="409-generation-conflict"),
    pytest.param(_invalid_body, 422, logging.WARNING, id="422-validation"),
    pytest.param(_unknown_route, 404, logging.WARNING, id="404-unknown-route"),
    pytest.param(_unhandled, 500, logging.ERROR, id="500-unhandled"),
]


@pytest.mark.parametrize(("call", "status", "level"), SCENARIOS)
async def test_every_response_carries_the_incoming_request_id(
    client: httpx.AsyncClient, call: Call, status: int, level: int
) -> None:
    client.headers["X-Request-ID"] = "req-abc-123"

    response = await call(client)

    assert response.status_code == status
    assert response.headers["X-Request-ID"] == "req-abc-123"


@pytest.mark.parametrize(("call", "status", "level"), SCENARIOS)
async def test_request_finished_is_logged_once_at_the_expected_level(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
    call: Call,
    status: int,
    level: int,
) -> None:
    caplog.clear()
    # Setup requests inside call() log too; only the last request is checked.
    response = await call(client)
    request_id = response.headers["X-Request-ID"]
    records = [r for r in _app_records(caplog) if r.__dict__["request_id"] == request_id]

    finished = [r for r in records if r.getMessage() == "request.finished"]
    assert len(finished) == 1
    [record] = finished
    assert record.levelno == level
    assert record.__dict__["status"] == status
    assert record.__dict__["method"] == response.request.method
    assert record.__dict__["path"] == response.request.url.path
    assert record.__dict__["duration_ms"] >= 0
    # Only request.finished and business events: the exception handler logs nothing.
    assert {r.name for r in records} <= {"app.request", "app.services"}
    if level < logging.ERROR:
        assert record.exc_info is None


async def test_request_id_is_generated_when_absent(client: httpx.AsyncClient) -> None:
    first = await _balance(client)
    second = await _balance(client)

    for response in (first, second):
        assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]


async def test_unhandled_exception_is_a_500_logged_with_traceback(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = await client.get("/test/boom", headers={"X-Request-ID": "req-500"})

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal Server Error", "code": "internal_error"}
    assert response.headers["X-Request-ID"] == "req-500"
    record = _finished(caplog)
    assert record.levelno == logging.ERROR
    assert record.__dict__["request_id"] == "req-500"
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], RuntimeError)


async def test_failure_after_the_response_started_is_logged_with_traceback(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Too late for a 500: the status line is already sent, but the error is still logged."""
    response = await client.get("/test/boom-mid-stream", headers={"X-Request-ID": "req-late"})

    assert response.headers["X-Request-ID"] == "req-late"
    record = _finished(caplog)
    assert record.levelno == logging.ERROR
    assert record.__dict__["status"] == 200
    assert record.exc_info is not None


async def test_server_error_response_without_exception_is_logged_as_error(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = await client.get("/test/unavailable")

    assert response.status_code == 503
    record = _finished(caplog)
    assert record.levelno == logging.ERROR
    assert record.__dict__["status"] == 503
    assert record.exc_info is None


async def test_empty_request_id_header_is_replaced_by_a_generated_one(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = await _balance_with_header(client, "")

    generated = response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", generated)
    assert _finished(caplog).__dict__["request_id"] == generated


async def _balance_with_header(client: httpx.AsyncClient, value: str | bytes) -> httpx.Response:
    # Raw bytes reach the server as they are; a str must be ASCII for httpx.
    headers: dict[str, str] | dict[bytes, bytes] = (
        {b"X-Request-ID": value} if isinstance(value, bytes) else {"X-Request-ID": value}
    )
    return await client.get("/balance", params={"user_id": str(ALICE)}, headers=headers)


async def test_request_that_ends_without_a_response_is_logged_not_crashed(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """No http.response.start: nothing to add the header to, but the request is still logged
    once, as a warning with no status, and the middleware raises nothing."""
    # httpx's ASGITransport asserts that a response was sent; a real server would just close
    # the connection. The point here is the server side: no exception, one record.
    with pytest.raises(AssertionError):
        await client.get("/test/silent/", headers={"X-Request-ID": "req-silent"})

    record = _finished(caplog)
    assert record.levelno == logging.WARNING
    assert record.__dict__["status"] is None
    assert record.__dict__["request_id"] == "req-silent"
    assert record.exc_info is None


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("r" * 129, id="too-long"),
        pytest.param("has space", id="space"),
        pytest.param("<script>", id="markup"),
        pytest.param('a"b', id="quote"),
        pytest.param(b"\xe9", id="non-ascii"),
    ],
)
async def test_unsafe_request_id_is_replaced_by_a_generated_one(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture, value: str | bytes
) -> None:
    """The id lands in every log record and in the response, so only a bounded, safe form
    of it is accepted (contracts/http-api.md)."""
    response = await _balance_with_header(client, value)

    generated = response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", generated)
    assert _finished(caplog).__dict__["request_id"] == generated


@pytest.mark.parametrize("value", ["r" * 128, "Req-1.2_x", "0"])
async def test_safe_request_id_is_echoed_as_is(client: httpx.AsyncClient, value: str) -> None:
    response = await _balance_with_header(client, value)

    assert response.headers["X-Request-ID"] == value
