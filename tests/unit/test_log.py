"""Structured logging (constitution XII, research.md R9)."""

import io
import json
import logging
import sys
import threading
import uuid
from datetime import datetime
from logging.handlers import QueueHandler
from types import TracebackType
from typing import Any

import pytest

from app.log import JsonFormatter, configure_logging, install_request_id_factory, request_id
from app.main import create_app
from tests.settings import make_settings

URL = "postgresql+asyncpg://user:secret@localhost:5432/credits_test"

ExcInfo = tuple[type[BaseException], BaseException, TracebackType]


def _record(
    message: str = "hello",
    level: int = logging.INFO,
    exc_info: ExcInfo | None = None,
    **extra: Any,
) -> logging.LogRecord:
    record = logging.LogRecord("app.test", level, __file__, 1, message, None, exc_info)
    record.__dict__.update(extra)
    return record


def _exc_info() -> ExcInfo:
    try:
        raise ValueError("boom")
    except ValueError:
        exc_type, exc, tb = sys.exc_info()
        assert exc_type is not None and exc is not None and tb is not None
        return exc_type, exc, tb


def test_formatter_writes_one_json_line_with_standard_fields() -> None:
    line = JsonFormatter().format(_record(request_id="req-1"))

    assert "\n" not in line
    data = json.loads(line)
    assert data["level"] == "INFO"
    assert data["logger"] == "app.test"
    assert data["message"] == "hello"
    assert data["request_id"] == "req-1"
    assert datetime.fromisoformat(data["ts"]).utcoffset() is not None
    assert "exc" not in data


def test_extra_fields_are_included_and_internal_attributes_are_not() -> None:
    user_id = uuid.uuid4()

    data = json.loads(JsonFormatter().format(_record(user_id=user_id, amount=10, ok=False)))

    assert data["user_id"] == str(user_id)
    assert data["amount"] == 10
    assert data["ok"] is False
    for internal in ("args", "msg", "msecs", "levelno", "pathname", "exc_info", "taskName"):
        assert internal not in data


def test_record_without_request_id_has_null_request_id() -> None:
    data = json.loads(JsonFormatter().format(_record()))

    assert data["request_id"] is None


def test_exception_goes_to_exc_and_message_stays_clean() -> None:
    line = JsonFormatter().format(_record("failed", logging.ERROR, _exc_info()))

    assert "\n" not in line
    data = json.loads(line)
    assert data["message"] == "failed"
    assert data["level"] == "ERROR"
    assert data["exc"].startswith("Traceback (most recent call last)")
    assert "ValueError: boom" in data["exc"]


# --- request_id context and the non-blocking pipeline (T058) ---------------------------


def test_record_factory_adds_request_id_from_context() -> None:
    install_request_id_factory()
    factory = logging.getLogRecordFactory()

    token = request_id.set("req-42")
    try:
        inside = factory("app.test", logging.INFO, __file__, 1, "x", None, None)
    finally:
        request_id.reset(token)
    outside = factory("app.test", logging.INFO, __file__, 1, "x", None, None)

    assert inside.__dict__["request_id"] == "req-42"
    assert outside.__dict__["request_id"] is None


def test_record_factory_is_installed_once() -> None:
    install_request_id_factory()
    factory = logging.getLogRecordFactory()

    install_request_id_factory()

    assert logging.getLogRecordFactory() is factory


def _lines(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_records_go_through_a_queue_to_one_json_line_each() -> None:
    stream = io.StringIO()
    root = logging.getLogger()

    with configure_logging("INFO", stream=stream):
        # The caller only enqueues: the root logger has a QueueHandler, no stream handler.
        assert any(isinstance(h, QueueHandler) for h in root.handlers)
        assert not any(type(h) is logging.StreamHandler for h in root.handlers)
        token = request_id.set("req-7")
        try:
            logging.getLogger("app.test").info("topup.credited", extra={"amount": 5})
            try:
                raise ValueError("boom")
            except ValueError:
                logging.getLogger("app.test").exception("request.finished")
        finally:
            request_id.reset(token)

    credited, failed = _lines(stream)
    assert credited["message"] == "topup.credited"
    assert credited["amount"] == 5
    assert credited["request_id"] == "req-7"
    assert failed["message"] == "request.finished"
    assert failed["level"] == "ERROR"
    assert failed["request_id"] == "req-7"
    assert "ValueError: boom" in failed["exc"]


def test_level_filters_records_and_setup_is_undone_on_exit() -> None:
    stream = io.StringIO()
    root = logging.getLogger()
    handlers_before, level_before = list(root.handlers), root.level

    with configure_logging("WARNING", stream=stream):
        logging.getLogger("app.test").info("hidden")
        logging.getLogger("app.test").warning("shown")

    assert [line["message"] for line in _lines(stream)] == ["shown"]
    assert root.handlers == handlers_before
    assert root.level == level_before


def test_uvicorn_logs_are_written_as_json_too() -> None:
    stream = io.StringIO()
    uvicorn_error = logging.getLogger("uvicorn.error")
    # As uvicorn's own dictConfig leaves it: a plain-text handler and no propagation.
    plain = logging.StreamHandler(io.StringIO())
    uvicorn_error.addHandler(plain)
    uvicorn_error.propagate = False
    try:
        with configure_logging("INFO", stream=stream):
            uvicorn_error.info("Application startup complete.")

        assert [line["logger"] for line in _lines(stream)] == ["uvicorn.error"]
        assert uvicorn_error.handlers == [plain]
        assert uvicorn_error.propagate is False
    finally:
        uvicorn_error.removeHandler(plain)
        uvicorn_error.propagate = True


async def test_app_lifespan_runs_logging_at_the_settings_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)
    app = create_app(make_settings(URL, db_pool_size=1, log_level="WARNING"))

    async with app.router.lifespan_context(app):
        logging.getLogger("app.test").info("hidden")
        logging.getLogger("app.test").warning("shown")

    assert [line["message"] for line in _lines(stream)] == ["shown"]


def test_disabled_uvicorn_access_log_stays_disabled() -> None:
    """`uvicorn --no-access-log` leaves uvicorn.access with no handlers and propagate=False;
    request.finished replaces it (research.md R9), so it must not be switched back on."""
    stream = io.StringIO()
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    try:
        with configure_logging("INFO", stream=stream):
            access.info('127.0.0.1:5000 - "GET /balance HTTP/1.1" 200')

        assert stream.getvalue() == ""
    finally:
        access.propagate = True


def test_uvicorn_color_message_is_not_logged() -> None:
    """uvicorn adds a copy of the message with ANSI colour codes; JSON keeps the plain one."""
    record = _record("Uvicorn running", color_message="\x1b[1mUvicorn running\x1b[0m")

    data = json.loads(JsonFormatter().format(record))

    assert data["message"] == "Uvicorn running"
    assert "color_message" not in data


def test_extra_fields_cannot_overwrite_core_fields() -> None:
    """A library's extra={"level": ...} must not break level-based filtering of the JSON."""
    record = _record(request_id="req-1")
    record.__dict__.update(level="high", logger="spoofed", ts="yesterday")

    data = json.loads(JsonFormatter().format(record))

    assert data["level"] == "INFO"
    assert data["logger"] == "app.test"
    assert datetime.fromisoformat(data["ts"]).utcoffset() is not None
    assert data["request_id"] == "req-1"


def test_level_also_filters_loggers_with_their_own_level() -> None:
    """uvicorn's dictConfig sets uvicorn.error to INFO; LOG_LEVEL=WARNING must still hide
    its INFO records, not just those of loggers that inherit the root level."""
    stream = io.StringIO()
    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_error.setLevel(logging.INFO)
    try:
        with configure_logging("WARNING", stream=stream):
            uvicorn_error.info("Application startup complete.")
            uvicorn_error.warning("shown")

        assert [line["message"] for line in _lines(stream)] == ["shown"]
    finally:
        uvicorn_error.setLevel(logging.NOTSET)


class _HeldStream(io.StringIO):
    """Blocks its first write until released, so later records wait in the queue."""

    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()

    def write(self, text: str) -> int:
        self.release.wait(timeout=5)
        return super().write(text)


def test_message_is_rendered_when_logged_not_when_written() -> None:
    """Rendering on the listener thread would show arguments as they are later."""
    stream = _HeldStream()
    params = {"amount": 1}

    with configure_logging("INFO", stream=stream):
        logging.getLogger("app.test").info("first")
        logging.getLogger("app.test").info("params %s", params)
        params["amount"] = 2
        stream.release.set()

    assert [line["message"] for line in _lines(stream)] == ["first", "params {'amount': 1}"]
