"""Domain rules that do not touch the database."""

import uuid
from dataclasses import dataclass
from enum import StrEnum


# Values of generations.status and ledger.type (data-model.md). The CHECK constraints in the
# schema (migration 0001) list the same strings; a JSON response carries the bare value.
class GenerationStatus(StrEnum):
    """Status of a generation: pending until the provider reports done or failed."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class OperationType(StrEnum):
    """Kind of a ledger operation: a topup, a generation charge or its refund."""

    TOPUP = "topup"
    CHARGE = "charge"
    REFUND = "refund"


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


def decide_complete(status: GenerationStatus, ok: bool) -> CompleteDecision:
    """What a provider result means for a generation in the given status (data-model.md).

    pending -> apply; a final status that matches the result -> noop (a replay);
    a final status that contradicts it -> conflict.
    """
    # == rather than is: a StrEnum member and the plain database string compare equal.
    if status == GenerationStatus.PENDING:
        return CompleteDecision.APPLY
    if (status == GenerationStatus.DONE) == ok:
        return CompleteDecision.NOOP
    return CompleteDecision.CONFLICT
