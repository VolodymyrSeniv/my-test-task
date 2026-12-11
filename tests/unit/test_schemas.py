import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas import (
    CompleteRequest,
    CompleteResponse,
    GenerationRequest,
    GenerationResponse,
    Operation,
    TopupRequest,
)

USER_ID = "a11ce000-0000-4000-8000-000000000001"
VALID_TOPUP: dict[str, Any] = {"user_id": USER_ID, "payment_id": "pay-1", "amount": 100}


def _with(**changes: Any) -> dict[str, Any]:
    return {**VALID_TOPUP, **changes}


def _without(field: str) -> dict[str, Any]:
    return {k: v for k, v in VALID_TOPUP.items() if k != field}


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(VALID_TOPUP, id="typical"),
        pytest.param(_with(amount=1), id="minimum-amount"),
        pytest.param(_with(payment_id="p" * 128), id="longest-payment-id"),
    ],
)
def test_valid_topup_is_accepted(body: dict[str, Any]) -> None:
    request = TopupRequest.model_validate(body)

    assert request.model_dump(mode="json") == body


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_with(amount=0), id="amount-zero"),
        pytest.param(_with(amount=-5), id="amount-negative"),
        pytest.param(_with(amount=10.5), id="amount-fractional"),
        pytest.param(_with(amount=10.0), id="amount-float-integral"),
        pytest.param(_with(amount="10"), id="amount-string"),
        pytest.param(_with(amount=True), id="amount-bool"),
        pytest.param(_without("amount"), id="amount-missing"),
        pytest.param(_with(user_id=""), id="user-id-empty"),
        pytest.param(_with(user_id="alice"), id="user-id-not-uuid"),
        pytest.param(_with(user_id=USER_ID[:-1]), id="user-id-truncated-uuid"),
        pytest.param(_with(user_id=42), id="user-id-number"),
        pytest.param(_without("user_id"), id="user-id-missing"),
        pytest.param(_with(payment_id=""), id="payment-id-empty"),
        pytest.param(_with(payment_id="p" * 129), id="payment-id-too-long"),
        pytest.param(_without("payment_id"), id="payment-id-missing"),
        # PostgreSQL text cannot store NUL: it must be a 422, not a 500 from the INSERT.
        pytest.param(_with(payment_id="p\x00"), id="payment-id-nul"),
    ],
)
def test_invalid_topup_is_rejected(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TopupRequest.model_validate(body)


def test_valid_generation_request_is_accepted() -> None:
    request = GenerationRequest.model_validate({"user_id": USER_ID})

    assert request.model_dump(mode="json") == {"user_id": USER_ID}


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"user_id": ""}, id="user-id-empty"),
        pytest.param({"user_id": "alice"}, id="user-id-not-uuid"),
        pytest.param({"user_id": USER_ID + "0"}, id="user-id-too-long"),
        pytest.param({"user_id": 42}, id="user-id-number"),
        pytest.param({}, id="user-id-missing"),
    ],
)
def test_invalid_generation_request_is_rejected(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GenerationRequest.model_validate(body)


@pytest.mark.parametrize("ok", [True, False])
def test_valid_complete_request_is_accepted(ok: bool) -> None:
    assert CompleteRequest.model_validate({"ok": ok}).ok is ok


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="ok-missing"),
        pytest.param({"ok": "true"}, id="ok-string"),
        pytest.param({"ok": 1}, id="ok-number"),
        pytest.param({"ok": None}, id="ok-null"),
    ],
)
def test_invalid_complete_request_is_rejected(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CompleteRequest.model_validate(body)


def test_status_and_operation_type_serialize_as_plain_strings() -> None:
    """The JSON contract: status and type are the bare strings, whatever Python type holds
    them (contracts/http-api.md)."""
    generation_id = "3268bed8-fdc8-4e22-aa25-ae831cecb33b"
    generation = GenerationResponse(
        id=generation_id, user_id=USER_ID, status="pending", balance=15
    ).model_dump_json()
    completed = CompleteResponse(
        id=generation_id, user_id=USER_ID, status="failed"
    ).model_dump_json()
    operation = Operation(
        id=1,
        type="refund",
        amount=10,
        payment_id=None,
        generation_id=generation_id,
        created_at="2026-12-11T18:48:15Z",
    ).model_dump_json()

    assert json.loads(generation)["status"] == "pending"
    assert json.loads(completed)["status"] == "failed"
    assert json.loads(operation)["type"] == "refund"
    assert '"status":"pending"' in generation
    assert '"type":"refund"' in operation
