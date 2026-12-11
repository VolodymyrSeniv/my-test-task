"""Structured JSON logging with stdlib logging (constitution XII, research.md R9)."""

import copy
import json
import logging
import queue
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from logging.handlers import QueueHandler, QueueListener
from typing import Any, TextIO

# The current request's id; set by the request middleware, None outside a request.
request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# Loggers uvicorn configures with its own plain-text handlers. Not uvicorn.access: the app
# runs with --no-access-log (request.finished replaces it), which leaves that logger silent.
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error")

# Attributes every LogRecord has; anything else on a record came from `extra`. Plus
# uvicorn's color_message, a copy of the message with ANSI colour codes.
_RECORD_ATTRIBUTES = frozenset(logging.makeLogRecord({}).__dict__) | {
    "message",
    "asctime",
    "color_message",
}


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
            # A library's extra={"level": ...} must not overwrite the fields log filtering
            # relies on; the core fields also stay first in the line.
            if key not in _RECORD_ATTRIBUTES and key not in data:
                data[key] = value
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        # default=str: UUIDs and other ids are logged as their text form.
        return json.dumps(data, default=str, ensure_ascii=False)


def install_request_id_factory() -> None:
    """Stamp every LogRecord with the current request_id.

    A record factory rather than a handler filter: then the id is on the record from the
    start, so pytest's caplog sees it too (research.md R9). Installing twice is a no-op.
    """
    previous = logging.getLogRecordFactory()
    if getattr(previous, "adds_request_id", False):
        return

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.request_id = request_id.get()
        return record

    factory.adds_request_id = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


class _PassThroughQueueHandler(QueueHandler):
    """Enqueue a copy with the message rendered now, the traceback left apart.

    The stock prepare() would also fold the traceback into the message, losing the separate
    exc field. The message itself is rendered here, on the caller's thread, so arguments
    changed after the call cannot alter what is written later by the listener.
    """

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        record = copy.copy(record)
        record.msg = record.getMessage()
        record.args = None
        return record


@contextmanager
def configure_logging(level: str, stream: TextIO | None = None) -> Iterator[None]:
    """Route all logging through a queue to one JSON line per record on stream (stdout).

    Callers only put records on an in-memory queue; a QueueListener thread formats and writes
    them, so a request never waits for output (NFR-005). uvicorn's loggers are redirected to
    the same pipeline. Everything is undone on exit, after the queue is drained.
    """
    install_request_id_factory()
    records: queue.Queue[logging.LogRecord] = queue.Queue(-1)
    output = logging.StreamHandler(stream if stream is not None else sys.stdout)
    output.setFormatter(JsonFormatter())
    listener = QueueListener(records, output, respect_handler_level=True)
    queue_handler = _PassThroughQueueHandler(records)
    # On the handler too: loggers with a level of their own (uvicorn.error is INFO) are not
    # filtered by the root logger's level when their records propagate.
    queue_handler.setLevel(level)

    root = logging.getLogger()
    root_level = root.level
    uvicorn_state = [
        (logger, list(logger.handlers), logger.propagate)
        for logger in map(logging.getLogger, _UVICORN_LOGGERS)
    ]
    for logger, _, _ in uvicorn_state:
        logger.handlers.clear()
        logger.propagate = True
    root.addHandler(queue_handler)
    root.setLevel(level)
    listener.start()
    try:
        yield
    finally:
        listener.stop()
        root.removeHandler(queue_handler)
        root.setLevel(root_level)
        for logger, handlers, propagate in uvicorn_state:
            logger.handlers[:] = handlers
            logger.propagate = propagate
