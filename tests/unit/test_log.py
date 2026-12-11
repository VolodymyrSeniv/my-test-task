"""Structured logging (constitution XII, research.md R9)."""

import json
import logging
import sys
import uuid
from datetime import datetime
from types import TracebackType
from typing import Any

from app.log import JsonFormatter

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
