import uuid

import pytest

from app.domain import (
    CompleteDecision,
    GenerationStatus,
    PaymentDetails,
    PaymentReplay,
    compare_payment,
    decide_complete,
)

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


@pytest.mark.parametrize(
    ("status", "ok", "decision"),
    [
        pytest.param(GenerationStatus.PENDING, True, CompleteDecision.APPLY, id="pending-ok"),
        pytest.param(GenerationStatus.PENDING, False, CompleteDecision.APPLY, id="pending-failed"),
        pytest.param(GenerationStatus.DONE, True, CompleteDecision.NOOP, id="done-same-result"),
        pytest.param(
            GenerationStatus.DONE, False, CompleteDecision.CONFLICT, id="done-contradicted"
        ),
        pytest.param(
            GenerationStatus.FAILED, True, CompleteDecision.CONFLICT, id="failed-contradicted"
        ),
        pytest.param(
            GenerationStatus.FAILED, False, CompleteDecision.NOOP, id="failed-same-result"
        ),
    ],
)
def test_decide_complete_covers_every_status_and_result(
    status: GenerationStatus, ok: bool, decision: CompleteDecision
) -> None:
    """The table in data-model.md, "Status transitions"."""
    assert decide_complete(status, ok) is decision


@pytest.mark.parametrize(
    ("status", "ok", "decision"),
    [
        pytest.param("pending", True, CompleteDecision.APPLY, id="pending"),
        pytest.param("done", True, CompleteDecision.NOOP, id="done-same-result"),
        pytest.param("failed", True, CompleteDecision.CONFLICT, id="failed-contradicted"),
    ],
)
def test_decide_complete_accepts_the_plain_database_string(
    status: str, ok: bool, decision: CompleteDecision
) -> None:
    """Generation.status comes from the database as str; a caller that forgets to wrap it in
    GenerationStatus must still get the right decision, not a silent CONFLICT."""
    assert decide_complete(status, ok) is decision  # type: ignore[arg-type]
