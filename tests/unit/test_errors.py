import logging

import pytest

from app.domain import (
    DomainError,
    GenerationConflict,
    GenerationNotFound,
    InsufficientCredits,
    PaymentConflict,
)
from app.errors import ErrorInfo, error_info


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (PaymentConflict(), ErrorInfo(409, "payment_conflict", logging.WARNING)),
        (InsufficientCredits(), ErrorInfo(402, "insufficient_credits", logging.INFO)),
        (GenerationNotFound(), ErrorInfo(404, "generation_not_found", logging.INFO)),
        (GenerationConflict(), ErrorInfo(409, "generation_conflict", logging.WARNING)),
    ],
)
def test_domain_error_maps_to_status_code_and_log_level(
    exc: DomainError, expected: ErrorInfo
) -> None:
    assert error_info(exc) == expected


def test_subclass_of_a_mapped_error_uses_the_parent_mapping() -> None:
    class UnknownUser(InsufficientCredits):
        pass

    assert error_info(UnknownUser()) == ErrorInfo(402, "insufficient_credits", logging.INFO)


def test_unmapped_domain_error_fails_loudly() -> None:
    with pytest.raises(LookupError, match="DomainError has no HTTP mapping"):
        error_info(DomainError())
