import pytest

from app.domain import PaymentDetails, PaymentReplay, compare_payment


def test_same_user_and_amount_is_a_duplicate() -> None:
    existing = PaymentDetails(user_id="alice", amount=100)

    assert compare_payment(existing, PaymentDetails("alice", 100)) is PaymentReplay.DUPLICATE


@pytest.mark.parametrize(
    "requested",
    [
        pytest.param(PaymentDetails("bob", 100), id="other-user"),
        pytest.param(PaymentDetails("alice", 50), id="other-amount"),
        pytest.param(PaymentDetails("bob", 50), id="other-user-and-amount"),
    ],
)
def test_different_user_or_amount_is_a_conflict(requested: PaymentDetails) -> None:
    existing = PaymentDetails(user_id="alice", amount=100)

    assert compare_payment(existing, requested) is PaymentReplay.CONFLICT
