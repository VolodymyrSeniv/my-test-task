"""Mapping of domain errors to HTTP responses.

This is the single source of the log level for expected 4xx responses: the request log
record uses it, and the exception handler does not log on its own.
"""

import logging
from dataclasses import dataclass

from app.domain import (
    DomainError,
    GenerationConflict,
    GenerationNotFound,
    InsufficientCredits,
    PaymentConflict,
)


@dataclass(frozen=True)
class ErrorInfo:
    status: int
    code: str
    log_level: int


_ERRORS: dict[type[DomainError], ErrorInfo] = {
    PaymentConflict: ErrorInfo(409, "payment_conflict", logging.WARNING),
    InsufficientCredits: ErrorInfo(402, "insufficient_credits", logging.INFO),
    GenerationNotFound: ErrorInfo(404, "generation_not_found", logging.INFO),
    GenerationConflict: ErrorInfo(409, "generation_conflict", logging.WARNING),
}


def error_info(exc: DomainError) -> ErrorInfo:
    """Mapping of the nearest mapped class in the exception's hierarchy."""
    for cls in type(exc).__mro__:
        if cls in _ERRORS:
            return _ERRORS[cls]
    raise LookupError(f"{type(exc).__name__} has no HTTP mapping in app.errors")
