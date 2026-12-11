"""Domain rules that do not touch the database."""

GENERATION_COST = 10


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
