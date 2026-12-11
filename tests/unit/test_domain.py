import uuid

import pytest

from app.domain import PaymentDetails, PaymentReplay, compare_payment

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
BOB = uuid.UUID("b0b00000-0000-4000-8000-000000000002")


def test_same_user_and_amount_is_a_duplicate() -> None:
    existing = PaymentDetails(user_id=ALICE, amount=100)

    assert compare_payment(existing, PaymentDetails(ALICE, 100)) is PaymentReplay.DUPLICATE


@pytest.mark.parametrize(
    "requested",
    [
        pytest.param(PaymentDetails(BOB, 100), id="other-user"),
        pytest.param(PaymentDetails(ALICE, 50), id="other-amount"),
        pytest.param(PaymentDetails(BOB, 50), id="other-user-and-amount"),
    ],
)
def test_different_user_or_amount_is_a_conflict(requested: PaymentDetails) -> None:
    existing = PaymentDetails(user_id=ALICE, amount=100)

    assert compare_payment(existing, requested) is PaymentReplay.CONFLICT
