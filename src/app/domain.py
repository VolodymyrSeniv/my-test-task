"""Domain rules that do not touch the database."""

import uuid
from dataclasses import dataclass
from enum import StrEnum


class DomainError(Exception):
    """An expected business failure; mapped to a 4xx response."""


class PaymentConflict(DomainError):
    """The payment_id was already used with a different user_id or amount."""


class InsufficientCredits(DomainError):
    """The user has fewer credits than one generation costs."""


class GenerationNotFound(DomainError):
    """No generation with the given id exists."""


class GenerationConflict(DomainError):
    """The reported result contradicts the generation's final status."""


@dataclass(frozen=True)
class PaymentDetails:
    user_id: uuid.UUID
    amount: int


class PaymentReplay(StrEnum):
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


def compare_payment(existing: PaymentDetails, requested: PaymentDetails) -> PaymentReplay:
    """Classify a topup whose payment_id was already processed."""
    if existing == requested:
        return PaymentReplay.DUPLICATE
    return PaymentReplay.CONFLICT


class CompleteDecision(StrEnum):
    APPLY = "apply"
    NOOP = "noop"
    CONFLICT = "conflict"


def decide_complete(status: str, ok: bool) -> CompleteDecision:
    """What a provider result means for a generation in the given status (data-model.md).

    pending -> apply; a final status that matches the result -> noop (a replay);
    a final status that contradicts it -> conflict.
    """
    if status == "pending":
        return CompleteDecision.APPLY
    if (status == "done") == ok:
        return CompleteDecision.NOOP
    return CompleteDecision.CONFLICT
