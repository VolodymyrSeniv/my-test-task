from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas import TopupRequest

VALID_TOPUP: dict[str, Any] = {"user_id": "alice", "payment_id": "pay-1", "amount": 100}


def _with(**changes: Any) -> dict[str, Any]:
    return {**VALID_TOPUP, **changes}


def _without(field: str) -> dict[str, Any]:
    return {k: v for k, v in VALID_TOPUP.items() if k != field}


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(VALID_TOPUP, id="typical"),
        pytest.param(_with(amount=1), id="minimum-amount"),
        pytest.param(_with(amount=1_000_000_000), id="maximum-amount"),
        pytest.param(_with(user_id="u" * 64, payment_id="p" * 128), id="longest-ids"),
    ],
)
def test_valid_topup_is_accepted(body: dict[str, Any]) -> None:
    request = TopupRequest.model_validate(body)

    assert request.model_dump() == body


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_with(amount=0), id="amount-zero"),
        pytest.param(_with(amount=-5), id="amount-negative"),
        pytest.param(_with(amount=10.5), id="amount-fractional"),
        pytest.param(_with(amount=10.0), id="amount-float-integral"),
        pytest.param(_with(amount="10"), id="amount-string"),
        pytest.param(_with(amount=True), id="amount-bool"),
        pytest.param(_with(amount=1_000_000_001), id="amount-above-limit"),
        pytest.param(_without("amount"), id="amount-missing"),
        pytest.param(_with(user_id=""), id="user-id-empty"),
        pytest.param(_with(user_id="u" * 65), id="user-id-too-long"),
        pytest.param(_without("user_id"), id="user-id-missing"),
        pytest.param(_with(payment_id=""), id="payment-id-empty"),
        pytest.param(_with(payment_id="p" * 129), id="payment-id-too-long"),
        pytest.param(_without("payment_id"), id="payment-id-missing"),
        # PostgreSQL text cannot store NUL: it must be a 422, not a 500 from the INSERT.
        pytest.param(_with(user_id="a\x00b"), id="user-id-nul"),
        pytest.param(_with(payment_id="p\x00"), id="payment-id-nul"),
    ],
)
def test_invalid_topup_is_rejected(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TopupRequest.model_validate(body)
