"""Structured JSON logging with stdlib logging (constitution XII, research.md R9)."""

import json
import logging
from datetime import UTC, datetime
from typing import Any

# Attributes every LogRecord has; anything else on a record came from `extra`.
_RECORD_ATTRIBUTES = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """One record -> one JSON object on one line.

    Fields: ts, level, logger, message, request_id, every `extra` field, and exc (the
    traceback) when the record carries an exception.
    """

    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for key, value in record.__dict__.items():
            if key not in _RECORD_ATTRIBUTES:
                data[key] = value
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        # default=str: UUIDs and other ids are logged as their text form.
        return json.dumps(data, default=str, ensure_ascii=False)
