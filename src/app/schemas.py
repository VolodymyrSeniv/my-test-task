"""HTTP request and response bodies (contracts/http-api.md).

Strict types on purpose: in lax mode Pydantic turns "10" and 10.0 into 10, while the
contract requires 422 for strings and fractional amounts.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr

# PostgreSQL text cannot store NUL; rejecting it here keeps such input a 422, not a 500.
_NO_NUL = r"^[^\x00]*$"

# user_id is the client's own identifier for the user, a UUID; the service never makes one.
UserId = uuid.UUID
PaymentId = Annotated[StrictStr, Field(min_length=1, max_length=128, pattern=_NO_NUL)]


class TopupRequest(BaseModel):
    user_id: UserId
    payment_id: PaymentId
    # The upper bound is Settings.max_topup_amount, checked by the endpoint (research.md R8).
    amount: Annotated[StrictInt, Field(gt=0)]


class TopupResponse(BaseModel):
    user_id: uuid.UUID
    payment_id: str
    credited: bool
    balance: int


GenerationStatus = Literal["pending", "done", "failed"]


class GenerationRequest(BaseModel):
    user_id: UserId


class GenerationResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    status: GenerationStatus
    balance: int


class CompleteRequest(BaseModel):
    # Strict: "true" or 1 are not a provider's answer; they get 422.
    ok: StrictBool


class CompleteResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    status: GenerationStatus


OperationType = Literal["topup", "charge", "refund"]


class Operation(BaseModel):
    """One ledger entry (data-model.md, ledger); amount is signed."""

    id: int
    type: OperationType
    amount: int
    payment_id: str | None
    generation_id: uuid.UUID | None
    created_at: datetime


class BalanceResponse(BaseModel):
    user_id: uuid.UUID
    balance: int
    operations: list[Operation]


class ErrorResponse(BaseModel):
    """Body of a domain error response (402, 404, 409)."""

    detail: str
    code: str
